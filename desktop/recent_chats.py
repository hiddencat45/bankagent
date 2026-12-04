"""Recent local conversations and server-owned restart restoration."""
from copy import deepcopy
import threading
from PySide6.QtWidgets import QPushButton, QMessageBox
from PySide6.QtCore import QObject, Signal, QTimer
from bankagent.agent.conversation_titles import current_title


class RecentChats(QObject):
    titles_loaded = Signal(object, object)
    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.items = owner, []
        self.reading = False
        self.titles_loaded.connect(self.receive_titles)
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.refresh_titles)
        self.remaining_reads = 0

    def after_reply(self):
        self.save(new_turn=True)
        self.remaining_reads = 4
        self.timer.start()

    def refresh_titles(self):
        owner = self.owner
        if (self.reading or owner.busy or owner.pending or not owner.client.token
                or owner.closed.is_set()):
            return
        self.remaining_reads -= 1
        if self.remaining_reads <= 0:
            self.timer.stop()
        if not self.items:
            return
        self.reading = True
        actor = owner.actor
        def read():
            try:
                rows = owner.client.conversation_list()
            except Exception:
                rows = None
            if not owner.closed.is_set():
                self.titles_loaded.emit(actor, rows)
        threading.Thread(target=read, daemon=True).start()

    def receive_titles(self, actor, rows):
        self.reading = False
        if actor != self.owner.actor or rows is None:
            return
        by_thread = {row['thread_id']:row['title'] for row in rows}
        changed = False
        for item in self.items:
            if item['actor']==actor and item['thread'] in by_thread:
                title = by_thread[item['thread']]
                changed = changed or item['title'] != title
                item['title'] = title
        if changed:
            self.refresh()

    def save(self, *, new_turn=False):
        owner = self.owner
        if not owner.thread or not owner.conversation.entries:
            return
        previous = next((row for row in self.items if row['thread']==owner.thread), {})
        results = [entry[1] for entry in owner.conversation.entries if entry[0]=='receipt']
        title = previous.get('title')
        if not title or (new_turn and owner.mode == '离线规则'):
            title = current_title({'query_results':results[-1:]}, title)
        item = {'actor':owner.actor, 'thread':owner.thread, 'title':title,
                'entries':deepcopy(owner.conversation.entries), 'draft':owner.input.text(),
                'history':owner.history.toPlainText(), 'last_query':owner.last_query,
                'wealth_context':deepcopy(owner.wealth_page.plan_panel.latest_context),
                'scroll':owner.conversation.verticalScrollBar().value()}
        self.items = [item]+[saved for saved in self.items if saved['thread'] != owner.thread]
        self.items = self.items[:5]
        self.refresh()

    def clear(self):
        self.items.clear()
        self.refresh()

    def request_clear(self):
        owner = self.owner
        if owner.busy or owner.pending or owner.uncertain:
            return
        choice = QMessageBox.question(owner, '清空本地会话',
            '删除当前账户保存在本机的最近会话及其中的资金计划？账单、资金、订单和公开产品资料不会删除。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if choice == QMessageBox.StandardButton.Yes:
            owner.run('conversations_cleared', owner.client.conversation_clear)

    def load(self, rows):
        cached = {item['thread']:item for item in self.items if item['actor']==self.owner.actor}
        loaded = [{**{'actor':self.owner.actor,'thread':row['thread_id'],'title':row['title'],
                         'persisted':True}, **cached.get(row['thread_id'],{}), 'title':row['title']} for row in rows[:5]]
        known = {item['thread'] for item in loaded}
        self.items = (loaded+[item for key,item in cached.items() if key not in known])[:5]
        self.refresh()

    def restored(self, data):
        from desktop.chat import presented_receipts
        history = data['history'] + ([{'role':'assistant','text':data['response']}] if data['response'] else [])
        entries = [('message',row['role'],row['text'],None,(),data['thread_id']) for row in history]
        entries += [('receipt',result,self.owner.summarize(result),data['thread_id'],intermediate)
                    for result,intermediate in presented_receipts(data['results'])]
        self.restore({'actor':self.owner.actor,'thread':data['thread_id'],'entries':entries,
            'history':'\n'.join(row['text'] for row in history), 'draft':'', 'scroll':0,
            'last_query':next((row['text'] for row in reversed(history) if row['role']=='user'),None),
            'wealth_context':data['wealth_context']})

    def refresh(self):
        owner = self.owner
        layout = owner.recent_list.layout()
        while layout.count():
            widget = layout.takeAt(0).widget()
            widget.deleteLater()
        visible = [item for item in self.items if item['actor']==owner.actor]
        owner.recent_toggle.setVisible(bool(visible))
        owner.recent_list.setVisible(bool(visible) and owner.recent_toggle.isChecked())
        owner.assistant_box.sync()
        for item in visible:
            button = QPushButton(item['title'])
            button.setObjectName('recentThread')
            button.setToolTip('打开保存在本机的对话')
            button.clicked.connect(lambda checked=False, saved=item:self.restore(saved))
            layout.addWidget(button)

    def restore(self, item):
        owner = self.owner
        if owner.busy or owner.pending or owner.uncertain or item['actor'] != owner.actor:
            return
        if item.get('persisted') and not item.get('entries'):
            if item['thread']==owner.thread:
                owner.toggle_assistant(True)
                return
            owner.run('conversation_restored', lambda:owner.client.conversation_restore(item['thread']))
            return
        self.save()
        owner.statement_controller.clear()
        owner.blocked = False
        owner.form_active = False
        owner.last_form = None
        owner.thread, owner.last_query = item['thread'], item['last_query']
        panel = owner.wealth_page.plan_panel
        panel.clear()
        if item.get('wealth_context'):
            panel.set_context(deepcopy(item['wealth_context']))
        owner.history.setPlainText(item['history'])
        owner.input.setText(item['draft'])
        latest = max(owner.conversation.statement_version, getattr(owner, 'latest_statement_version', 0))
        owner.conversation.clear()
        owner.conversation.restoring = True
        for entry in item['entries']:
            if entry[0]=='message':
                _, role, value, name, replies, thread = entry
                owner.conversation.add_message(role, value, display_name=name, date_replies=replies, thread=thread)
            else:
                owner.conversation.add_receipt(*entry[1:])
        owner.conversation.restoring = False
        owner.conversation.mark_statement_version(latest)
        owner.assistant_box.progress.reset()
        owner.toggle_assistant(True)
        owner.controls()
        QTimer.singleShot(0, lambda:owner.conversation.verticalScrollBar().setValue(item['scroll']))
