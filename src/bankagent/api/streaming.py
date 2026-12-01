"""Opt-in streaming and cooperative cancellation for the existing Agent graph."""
import asyncio
import queue
import threading

from fastapi import Request
from fastapi.responses import StreamingResponse
from bankagent.agent.progress import RunProgress
from bankagent.api import events
from bankagent.api.contracts import ApiError


def install_cancel(app, service):
    service.active_runs = {}

    @app.post('/agent/cancel')
    async def cancel(request: Request):
        session = service.sessions.resolve(request.headers.get('authorization'))
        try:
            body = await request.json()
        except ValueError:
            raise ApiError('INVALID_REQUEST', '停止请求格式无效。', 400) from None
        if not isinstance(body, dict) or set(body) != {'thread_id', 'request_id'} or not all(isinstance(v, str) for v in body.values()):
            raise ApiError('INVALID_REQUEST', '请指定当前查询。', 400)
        service.sessions.require_thread(session, body['thread_id'])
        with service.lock:
            run = service.active_runs.get((body['thread_id'], body['request_id']))
            if run is None or run.done.is_set():
                raise ApiError('RUN_FINISHED', '本次查询已结束，请核对实际结果。', 409)
            if not run.cancel():
                raise ApiError('EXECUTION_IN_PROGRESS', '已确认操作正在核对执行结果，不能用停止查询撤销。', 409)
        return {'status': 'STOP_REQUESTED'}


def response(service, prepared):
    cfg, graph_input, previous, base = prepared
    output = queue.Queue()
    def emit(name, values):
        output.put(events.format_sse(name, getattr(events, name)(**base, **values)))
    # Only new chat requests are cancellable. Form/resume/replay keep the original execution semantics.
    cancellable = isinstance(graph_input, dict) and 'message' in graph_input
    progress = RunProgress(emit, cancellable=cancellable)
    key = (base['thread_id'], base['request_id'])
    with service.lock:
        service.active_runs[key] = progress

    def work():
        try:
            with progress.bind():
                for frame in service.stream(*prepared):
                    output.put(frame)
        finally:
            with service.lock:
                progress.done.set()
                service.active_runs.pop(key, None)
            output.put(None)
            service.running.release()

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    async def body():
        try:
            while True:
                item = await asyncio.to_thread(output.get)
                if item is None:
                    break
                yield item
        finally:
            if not progress.done.is_set():
                progress.cancel()
            # The worker owns the running gate, including after client disconnect.

    return StreamingResponse(body(), media_type='text/event-stream',
                             headers={'X-Accel-Buffering': 'no'})
