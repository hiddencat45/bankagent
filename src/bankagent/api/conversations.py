"""Local archives made only from server-owned conversational state."""
import json
import re
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor

from fastapi import Request
from bankagent.api.contracts import ApiError
from bankagent.banking.bank_types import TrustedContext
from bankagent.banking.statements import redact
from bankagent.agent.conversation_titles import current_title, fallback_title, summarize_title


def public_text(text):
    return re.sub(r'(?:密码|口令|验证码|OTP|API\s*KEY|密钥)\s*[:：=]?\s*\S+',
                  '[敏感信息已隐藏]', redact(text), flags=re.I)


class ConversationArchive:
    def __init__(self, service, store):
        self.service, self.store = service, store
        self.titles = ThreadPoolExecutor(max_workers=1, thread_name_prefix='conversation-title')
        self.pending_titles = {}

    def connection(self):
        conn = self.store._connection()
        conn.execute('CREATE TABLE IF NOT EXISTS conversation_archives '
                     '(owner TEXT, account TEXT, thread TEXT, updated TEXT, content TEXT, '
                     'PRIMARY KEY(owner, account, thread))')
        return conn

    def close(self, conn):
        if self.store.memory is None:
            conn.close()

    def capture(self, state, thread):
        if state.get('authorized') or state.get('status') not in {'COMPLETED', 'NEEDS_CLARIFICATION'}:
            return
        owner, account = state['user_id'], state['account_id']
        history = [{'role':row['role'], 'text':public_text(row['text'])} for row in state.get('history', [])
                   if row.get('role') in {'user','assistant'}]
        if not history:
            return
        context = TrustedContext(owner, account, 'archive')
        filters = self.service.runtime.statement_tools.current(context, thread)
        # No State merge: only these conversational fields survive a restart.
        content = {'history':history, 'response':public_text(state.get('response','')),
                   'wealth_reference':deepcopy(state.get('wealth_reference') or {}),
                   'statement_filters':filters}
        content['results'] = [deepcopy(result) for result in (state.get('query_results') or [state.get('result') or {}])
            if result.get('operation') in {'STATEMENT_QUERY','STATEMENT_OVERVIEW','STATEMENT_DETAILS','WEALTH_PLAN','WEALTH_TERMS'}]
        previous = self.read(owner, account, thread) or {}
        content['title'] = (previous['title'] if previous.get('title_turns') and getattr(self.service, 'title_model', None)
                            else current_title(state, previous.get('title')))
        content['title_turns'] = previous.get('title_turns', 0)
        content['turn_count'] = previous.get('turn_count', 0) + 1
        content['title_revision'] = state.get('request_id') or uuid4().hex
        with self.store.lock:
            conn = self.connection()
            try:
                with conn:
                    conn.execute('INSERT OR REPLACE INTO conversation_archives VALUES (?,?,?,?,?)',
                        (owner,account,thread,self.service.analysis_clock().isoformat(),json.dumps(content,ensure_ascii=False)))
                    conn.execute('DELETE FROM conversation_archives WHERE owner=? AND account=? AND thread NOT IN '
                        '(SELECT thread FROM conversation_archives WHERE owner=? AND account=? ORDER BY updated DESC,rowid DESC LIMIT 10)',
                        (owner,account,owner,account))
            finally:
                self.close(conn)
        turns = content['turn_count']
        if getattr(self.service, 'title_model', None) and (not content['title_turns'] or turns >= content['title_turns']+3):
            self.schedule_title(owner, account, thread, content, turns)

    def schedule_title(self, owner, account, thread, content, turns):
        key = (owner, account, thread)
        with self.store.lock:
            running = key in self.pending_titles
            self.pending_titles[key] = (content, turns)
            if running:
                return

        def generate():
            while True:
                with self.store.lock:
                    current_job = self.pending_titles[key]
                snapshot, count = current_job
                title = summarize_title(self.service.title_model, snapshot['history'],
                                        snapshot['response'], snapshot['title'])
                with self.store.lock:
                    if self.pending_titles[key] is not current_job:
                        continue
                    del self.pending_titles[key]
                    conn = self.connection()
                    try:
                        found = conn.execute('SELECT content FROM conversation_archives WHERE owner=? AND account=? AND thread=?', key).fetchone()
                        if not found:
                            return
                        current = json.loads(found['content'])
                        if current.get('title_revision') != snapshot['title_revision']:
                            return
                        current.update(title=title, title_turns=count)
                        with conn:
                            conn.execute('UPDATE conversation_archives SET content=? WHERE owner=? AND account=? AND thread=?',
                                         (json.dumps(current, ensure_ascii=False), *key))
                    finally:
                        self.close(conn)
                    return
        self.titles.submit(generate)

    def read(self, owner, account, thread=None):
        with self.store.lock:
            conn = self.connection()
            try:
                rows = conn.execute('SELECT thread,updated,content FROM conversation_archives '
                                    'WHERE owner=? AND account=? ORDER BY updated DESC,rowid DESC', (owner,account)).fetchall()
                items = [{'thread_id':r['thread'], 'updated':r['updated'], **json.loads(r['content'])} for r in rows]
                return next((r for r in items if r['thread_id']==thread), None) if thread else items
            finally:
                self.close(conn)

    def clear(self, owner, account):
        with self.store.lock:
            conn = self.connection()
            try:
                with conn:
                    conn.execute('DELETE FROM conversation_archives WHERE owner=? AND account=?', (owner,account))
            finally:
                self.close(conn)

    def clear_all(self):
        with self.store.lock:
            conn = self.connection()
            try:
                with conn:
                    conn.execute('DELETE FROM conversation_archives')
            finally:
                self.close(conn)


def install_conversations(app, service, store):
    archive = service.conversation_archive = ConversationArchive(service, store)

    @app.on_event('shutdown')
    def close_titles():
        archive.titles.shutdown(wait=True, cancel_futures=True)
        if getattr(service, 'title_model', None):
            service.title_model.close()

    @app.get('/agent/conversations')
    def listing(request: Request):
        session = service.sessions.resolve(request.headers.get('authorization'))
        return {'conversations':[{'thread_id':row['thread_id'], 'updated':row['updated'],
                'title':row.get('title') or fallback_title({'query_results':row.get('results',[])})}
                for row in archive.read(session.user_id, session.account_id)]}

    @app.delete('/agent/conversations')
    def clear(request: Request):
        session = service.sessions.resolve(request.headers.get('authorization'))
        service.reserve()
        try:
            sessions = service.sessions.account_sessions(session)
            threads = {thread for current in sessions for thread in current.threads}
            threads.update(r['thread_id'] for r in archive.read(session.user_id,session.account_id))
            for thread in threads:
                snapshot = service.graph.get_state({'configurable':{'thread_id':thread}})
                if snapshot.next or (snapshot.values.get('authorized') and snapshot.values.get('status') == 'FAILED'):
                    raise ApiError('RUN_BUSY','请先处理待确认操作或核对未确定的业务结果，再清空会话。',409)
            archive.clear(session.user_id,session.account_id)
            for thread in threads:
                service.saver.delete_thread(thread)
                service.runtime.forget_clarification(session.user_id,thread)
                service.runtime.statement_tools.contexts.pop((session.user_id,session.account_id,thread),None)
                if service.runtime.query_agent:
                    service.runtime.query_agent.forget(TrustedContext(session.user_id,session.account_id,'clear'),thread)
            for current in sessions:
                current.threads.clear()
            return {'cleared':True}
        finally:
            service.running.release()

    @app.post('/agent/conversations/{thread}/restore')
    def restore(request: Request, thread: str):
        session = service.sessions.resolve(request.headers.get('authorization'))
        service.reserve()
        try:
            row = archive.read(session.user_id, session.account_id, thread)
            if row is None:
                raise ApiError('CONVERSATION_NOT_FOUND','此对话不存在或不属于当前账户。',404)
            cfg = {'configurable':{'thread_id':thread}}
            snapshot = service.graph.get_state(cfg)
            if snapshot.next or snapshot.values.get('authorized'):
                raise ApiError('RUN_BUSY','请先处理此对话当前的业务，查询原结果后再继续。',409)
            from bankagent.agent.agent_graph import _cleared
            seed = {**_cleared(), 'user_id':session.user_id, 'account_id':session.account_id,
                    'request_id':'restore-'+uuid4().hex, 'status':'COMPLETED', 'message':'',
                    'history':row['history'], 'response':row['response'],
                    'wealth_reference':row['wealth_reference']}
            service.saver.delete_thread(thread)
            service.challenge_by_thread.pop(thread,None)
            if service.runtime.query_agent:
                service.runtime.query_agent.forget(TrustedContext(session.user_id,session.account_id,'restore'),thread)
            service.graph.update_state(cfg, seed, as_node='compose_response')
            service.sessions.register_thread(session, thread)
            if row.get('statement_filters') is not None:
                service.runtime.statement_tools.contexts[(session.user_id,session.account_id,thread)] = {
                    'filters':row['statement_filters'], 'expires':service.runtime.statement_tools.clock()+timedelta(minutes=30)}
            from bankagent.agent.wealth_plans import with_public_plan
            plan = with_public_plan({'wealth_reference':row['wealth_reference'],
                                     'plan_view':row['wealth_reference'].get('plan_mode','current'),
                                     'status':'COMPLETED', 'response':''})
            return {**{key:row[key] for key in ('thread_id','history','response','updated')},
                    'results':row.get('results', []),
                    'wealth_context':(plan.get('result') or {}).get('data',{}).get('plan_context')}
        finally:
            service.running.release()
