"""A few recent conversations in the current local service session."""
from copy import deepcopy
from PySide6.QtWidgets import QPushButton
from PySide6.QtCore import QTimer


class RecentChats:
    def __init__(self, owner):
        self.owner, self.items = owner, []

    def save(self):
        owner = self.owner
        if not owner.thread or not owner.conversation.entries:
            return
        messages = [entry[2] for entry in owner.conversation.entries
                    if entry[0]=='message' and entry[1]=='user']
        item = {'actor':owner.actor, 'thread':owner.thread, 'title':(messages[0] if messages else '对话')[:22],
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

    def refresh(self):
        owner = self.owner
        layout = owner.recent_list.layout()
        while layout.count():
            widget = layout.takeAt(0).widget()
            widget.deleteLater()
        visible = [item for item in self.items if item['actor']==owner.actor]
        owner.recent_toggle.setVisible(bool(visible))
        for item in visible:
            button = QPushButton(item['title'])
            button.setObjectName('quietAction')
            button.setToolTip('回到本次运行中的对话，保留其上下文')
            button.clicked.connect(lambda checked=False, saved=item:self.restore(saved))
            layout.addWidget(button)

    def restore(self, item):
        owner = self.owner
        if owner.busy or owner.pending or owner.uncertain or item['actor'] != owner.actor:
            return
        self.save()
        owner.statement_controller.clear()
        owner.thread, owner.last_query = item['thread'], item['last_query']
        panel = owner.wealth_page.plan_panel
        panel.clear()
        if item.get('wealth_context'):
            panel.set_context(deepcopy(item['wealth_context']))
        owner.history.setPlainText(item['history'])
        owner.input.setText(item['draft'])
        latest = max(owner.conversation.statement_version, getattr(owner, 'latest_statement_version', 0))
        owner.conversation.clear()
        for entry in item['entries']:
            if entry[0]=='message':
                _, role, value, name, replies, thread = entry
                owner.conversation.add_message(role, value, display_name=name, date_replies=replies, thread=thread)
            else:
                owner.conversation.add_receipt(*entry[1:])
        owner.conversation.mark_statement_version(latest)
        owner.assistant_box.progress.reset()
        owner.toggle_assistant(True)
        owner.controls()
        QTimer.singleShot(0, lambda:owner.conversation.verticalScrollBar().setValue(item['scroll']))
