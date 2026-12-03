"""Visible evidence, one answer container, and followups using the existing request flow."""
from copy import deepcopy
from types import SimpleNamespace

from test_wealth_chat import chat  # shared Qt fixture
from bankagent.agent.wealth_answer import finish, terms_outcome
from bankagent.banking.wealth import PRODUCT_BY_CODE


def test_stream_final_evidence_and_followup_share_one_message(chat):
    from PySide6.QtWidgets import QPushButton, QWidget, QLabel
    from desktop.preview import PreviewWindow
    view, app = chat
    output = finish(terms_outcome(PRODUCT_BY_CODE['5811323020'],'费用',{}),'费用',None)
    view.add_message('user','这款费用是多少')
    view.stream_frame('message',{'stream_phase':'preview','text':'正在核对费用'})
    view.flush_stream()
    bubble = view.rows[-1][1]
    label = view.live_reply['label']
    view.add_turn([('message',{'text':output['response']}),
                   ('card',{'type':'result','payload':output['result']})],PreviewWindow.summarize)
    app.processEvents()
    assert len(view.rows) == 2 and view.rows[-1][1] is bubble
    assert label is view.rows[-1][1].findChild(QLabel,'streamReply')
    evidence = bubble.findChild(QWidget,'wealthEvidence')
    toggle = bubble.findChild(QPushButton,'wealthEvidenceToggle')
    assert evidence.isHidden()
    assert any('微众银行' in w.text() and '5811323020' in w.text() for w in bubble.findChildren(QLabel) if w.isVisible())
    assert not any('https://' in w.text() for w in bubble.findChildren(QLabel) if w.isVisible())
    toggle.click(); app.processEvents()
    assert evidence.isVisible() and '收起' in toggle.text()
    assert any('第24页' in w.text() for w in evidence.findChildren(QLabel))
    sent = []; view.reply_requested.connect(sent.append)
    bubble.findChildren(QPushButton,'productFollowup')[0].click()
    assert sent == ['微众银行渠道的5811323020，费用具体怎么算？']
    # Saved entries restore the same answer/evidence relationship, without rerunning the model.
    entries = deepcopy(view.entries); view.clear()
    for kind,*args in entries:
        if kind == 'message':
            role,text,name,dates,thread = args
            view.add_message(role,text,display_name=name,date_replies=dates,thread=thread)
        else:
            view.add_receipt(*args)
    assert len(view.rows) == 2
    assert view.rows[-1][1].findChild(QWidget,'wealthEvidence').isHidden()


def test_legacy_recommendation_evidence_is_collapsed(chat):
    from PySide6.QtWidgets import QPushButton, QWidget, QLabel
    view, app = chat
    source = PRODUCT_BY_CODE['5811323020']['source']
    view.add_message('assistant','费用较低。\n条款依据 · 微众银行代销 · 2026-08-27\n[C1] 第24页　完整费用原文\n'+source)
    app.processEvents()
    assert not any('完整费用原文' in w.text() for w in view.findChildren(QLabel) if w.isVisible())
    view.findChild(QPushButton,'wealthEvidenceToggle').click(); app.processEvents()
    assert view.findChild(QWidget,'wealthEvidence').isVisible()


def test_followup_during_query_uses_existing_replacement_and_pending_keeps_draft():
    from desktop.preview import PreviewWindow
    class Field:
        value = ''
        def setText(self, value): self.value = value
    sent = []
    owner = SimpleNamespace(busy=True,blocked=False,pending=None,uncertain=False,
                            _can_replace_query=True,input=Field(),status=Field(),send=sent.append)
    PreviewWindow.send_wealth_reply(owner,'费用呢？')
    assert sent == ['费用呢？']
    owner.pending = object()
    PreviewWindow.send_wealth_reply(owner,'换一款看看')
    assert sent == ['费用呢？'] and owner.input.value == '换一款看看'
    assert '待确认' in owner.status.value
