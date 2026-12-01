"""Actual incremental transport, verified RAG chunks and cooperative cancellation."""
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from bankagent.agent.model_providers import OpenAICompatibleModel, ProviderConfig
from bankagent.agent.progress import RunProgress, QueryCancelled
from bankagent.agent.wealth_qa import _model_points
from bankagent.api.events import format_sse, status, done
from bankagent.api.server import create_app
from desktop.streaming import Decoder
from test_api_http import login, chat, result, confirmation
from test_query_loop import Scripted, call, answer


def sse(delta, finish=None):
    return ('data: '+json.dumps({'choices':[{'delta':delta,'finish_reason':finish}]}, ensure_ascii=False)+'\n\n').encode()


def test_provider_fragments_are_assembled_before_tools_and_reasoning_stays_private():
    raw = sse({'role':'assistant','reasoning_content':'private reasoning'})
    raw += sse({'tool_calls':[{'index':0,'id':'c1','type':'function',
                              'function':{'name':'get_balance','arguments':'{'}}]})
    raw += sse({'tool_calls':[{'index':0,'function':{'arguments':'}'}}]}, 'tool_calls')
    raw += b'data: [DONE]\n\n'
    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, content=raw, headers={'Content-Type':'text/event-stream'})
    model = OpenAICompatibleModel(ProviderConfig(api_key='test-only-placeholder'), transport=httpx.MockTransport(respond))
    public = []
    try:
        with RunProgress(lambda name,data:public.append((name,data))).bind():
            outcome = model.complete_tools([],[])
        assert requests[0]['stream'] is True
        assert outcome['tool_calls'][0]['function'] == {'name':'get_balance','arguments':'{}'}
        assert not public
    finally:
        model.close()


@pytest.mark.parametrize('tail', [b'', sse({}, 'length')+b'data: [DONE]\n\n'])
def test_incomplete_provider_output_cannot_execute(tail):
    raw = sse({'tool_calls':[{'index':0,'id':'c','function':{'name':'get_balance','arguments':'{'}}]})+tail
    model = OpenAICompatibleModel(ProviderConfig(api_key='test-only-placeholder'),
        transport=httpx.MockTransport(lambda r:httpx.Response(200,content=raw,headers={'Content-Type':'text/event-stream'})))
    try:
        with RunProgress(lambda *x:None).bind(), pytest.raises(RuntimeError):
            model.complete_tools([],[])
    finally:
        model.close()


def test_rag_point_arrives_while_provider_is_still_generating():
    delivered = threading.Event()
    public = []
    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield sse({'tool_calls':[{'index':0,'id':'explain','function':{
                'name':'answer_with_evidence','arguments':'{"points":[{"text":"最低持有7天。","refs":["C1"]}'}}]})
            assert delivered.wait(2), 'point was buffered until provider end'
            yield sse({'tool_calls':[{'index':0,'function':{'arguments':']}'}}]},'tool_calls')
            yield b'data: [DONE]\n\n'
    def emit(name, data):
        public.append((name,data))
        if name == 'message':
            delivered.set()
    model = OpenAICompatibleModel(ProviderConfig(api_key='test-only-placeholder'),
        transport=httpx.MockTransport(lambda r:httpx.Response(200,stream=Chunks(),headers={'Content-Type':'text/event-stream'})))
    try:
        with RunProgress(emit).bind():
            points = _model_points(model, '持有多久', '测试产品', {'C1':'最低持有7天。'})
        assert points == ['最低持有7天。 [C1]']
        assert public[0][1]['source'] == 'validated_model'
    finally:
        model.close()


def test_rag_unsupported_number_never_streams():
    raw = sse({'tool_calls':[{'index':0,'id':'explain','function':{
        'name':'answer_with_evidence','arguments':'{"points":[{"text":"最低持有2天。","refs":["C1"]}]}'}}]},'tool_calls')+b'data: [DONE]\n\n'
    model = OpenAICompatibleModel(ProviderConfig(api_key='test-only-placeholder'),
        transport=httpx.MockTransport(lambda r:httpx.Response(200,content=raw,headers={'Content-Type':'text/event-stream'})))
    public = []
    try:
        with RunProgress(lambda *args:public.append(args)).bind():
            assert _model_points(model,'多久','测试产品',{'C1':'最低持有7天。'}) == []
        assert not public
    finally:
        model.close()


def test_opt_in_records_actual_tool_steps_and_keeps_existing_contract():
    model = Scripted(call('get_balance',{}),answer())
    with TestClient(create_app(demo=True,query_model=model),base_url='http://localhost') as api:
        auth = login(api)
        response = api.post('/agent/chat',headers={**auth,'X-Bankagent-Stream':'1'},json={'message':'我的账户余额'})
        decoder = Decoder()
        for byte in response.content:
            decoder.feed(bytes([byte]))
        frames = decoder.finish()
        steps = [d['activity'] for e,d in frames if e=='status' and
                 d.get('activity',{}).get('label')=='查询账户余额']
        assert [s['phase'] for s in steps] == ['started','completed']
        assert all(s['label']=='查询账户余额' for s in steps)
        assert frames[0][1]['cancellable'] is True
        assert result(frames)['data']['balance_minor'] == 500000
        assert len([1 for e,d in frames if e=='message']) == 1
        assert not api.app.state.service.active_runs


def test_cancel_owner_and_stop_then_other_query():
    entered, release = threading.Event(), threading.Event()
    class Slow(Scripted):
        def complete_tools(self,*args,**kwargs):
            if not entered.is_set():
                entered.set()
                assert release.wait(5)
            return super().complete_tools(*args,**kwargs)
    model = Slow(call('get_balance',{},'old'),call('get_balance',{},'new'),answer())
    with TestClient(create_app(demo=True,query_model=model),base_url='http://localhost') as api:
        auth = login(api)
        other = login(api)
        outputs = []
        thread = threading.Thread(target=lambda:outputs.append(api.post('/agent/chat',
            headers={**auth,'X-Bankagent-Stream':'1'},json={'message':'查询余额'})))
        thread.start()
        try:
            assert entered.wait(3)
            key = next(iter(api.app.state.service.active_runs))
            identity = dict(zip(('thread_id','request_id'),key))
            assert api.post('/agent/cancel',headers=other,json=identity).status_code in {403,404}
            assert api.post('/agent/cancel',headers=auth,json=identity).json()['status']=='STOP_REQUESTED'
            busy = api.post('/agent/chat',headers=auth,json={'message':'余额'})
            assert busy.status_code == 409
        finally:
            release.set()
            thread.join(5)
        decoder = Decoder()
        decoder.feed(outputs[0].content)
        frames = decoder.finish()
        assert frames[-1][1]['status']=='REJECTED'
        assert not any(e=='card' for e,_ in frames)
        next_run = chat(api,auth,message='现在查余额',thread_id=key[0])
        assert result(next_run)['data']['balance_minor']==500000


def test_decoder_rejects_incomplete_and_changed_identity():
    base = {'thread_id':'t','request_id':'r','mode':'model'}
    first = format_sse('status',status(**base,step='started',status_value='PROCESSING')).encode()
    decoder = Decoder()
    assert decoder.feed(first)[0][0]=='status'
    with pytest.raises(ValueError):
        decoder.finish()
    with pytest.raises(ValueError):
        decoder.feed(format_sse('done',done(**{**base,'request_id':'other'},status_value='COMPLETED')).encode())


def test_approved_execution_cannot_be_cancelled_or_duplicated(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    with TestClient(create_app(demo=True),base_url='http://localhost') as api:
        auth = login(api)
        thread_id, intr = confirmation(api,auth,40)
        service = api.app.state.service
        execute = service.runtime.registry.execute
        executed = []
        def slow(scenario,operation,params,context):
            if operation == 'TRANSFER':
                entered.set()
                assert release.wait(5)
                executed.append(operation)
            return execute(scenario,operation,params,context)
        monkeypatch.setattr(service.runtime.registry,'execute',slow)
        outputs = []
        payload = {'thread_id':thread_id,'resume':{'challenge_id':intr['challenge_id'],'decision':'approve'}}
        thread = threading.Thread(target=lambda:outputs.append(api.post('/agent/chat',
            headers={**auth,'X-Bankagent-Stream':'1'},json=payload)))
        thread.start()
        try:
            assert entered.wait(3)
            key = next(iter(service.active_runs))
            denied = api.post('/agent/cancel',headers=auth,json=dict(zip(('thread_id','request_id'),key)))
            assert denied.status_code == 409 and denied.json()['code']=='EXECUTION_IN_PROGRESS'
        finally:
            release.set()
            thread.join(5)
        decoder = Decoder()
        decoder.feed(outputs[0].content)
        assert result(decoder.finish())['status']=='COMPLETED'
        assert api.post('/agent/chat',headers={**auth,'X-Bankagent-Stream':'1'},json=payload).status_code==200
        assert executed == ['TRANSFER']
        assert result(chat(api,auth,message='余额'))['data']['balance_minor']==496000


def test_provider_without_streaming_uses_buffered_online_response():
    requests = []
    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if payload.get('stream'):
            return httpx.Response(400,json={'error':'stream unsupported'})
        return httpx.Response(200,json={'choices':[{'message':call('get_balance',{}),'finish_reason':'tool_calls'}]})
    model = OpenAICompatibleModel(ProviderConfig(api_key='test-only-placeholder'),transport=httpx.MockTransport(respond))
    try:
        with RunProgress(lambda *x:None).bind():
            assert model.complete_tools([],[])['tool_calls'][0]['function']['name']=='get_balance'
            model.complete_tools([],[])
        assert [r.get('stream',False) for r in requests]==[True,False,False]
        assert model.health()
    finally:
        model.close()


def test_cancelling_provider_stream_does_not_mark_model_unavailable():
    entered, closed = threading.Event(), threading.Event()
    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield sse({'role':'assistant'})
            entered.set()
            assert closed.wait(5)
            raise httpx.ReadError('closed')
        def close(self):
            closed.set()
    model=OpenAICompatibleModel(ProviderConfig(api_key='test-only-placeholder'),
        transport=httpx.MockTransport(lambda r:httpx.Response(200,stream=Chunks(),headers={'Content-Type':'text/event-stream'})))
    progress=RunProgress(lambda *x:None)
    outcomes=[]
    def work():
        try:
            with progress.bind():
                model.complete_tools([],[])
        except Exception as exc:
            outcomes.append(type(exc))
    worker=threading.Thread(target=work)
    worker.start()
    try:
        assert entered.wait(3)
        progress.cancel()
        worker.join(5)
        assert outcomes==[QueryCancelled]
        assert model.health()
    finally:
        closed.set()
        worker.join(5)
        model.close()
