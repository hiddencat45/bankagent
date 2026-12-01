"""First-use onboarding stays optional for browsing and never writes implicitly."""
from copy import deepcopy
import pytest
from bankagent.banking.wealth import PRODUCTS
from test_wealth import FIELDS,ANSWERS


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from desktop.wealth import WealthPage
    app=QApplication.instance() or QApplication([])
    p=WealthPage();p.interview_events=[];p.interview_requested.connect(lambda:p.interview_events.append('start'))
    p.resize(1000,800);p.show()
    p.set_data(dict(products=PRODUCTS,recommendations=[],profile=None,profile_valid=False,
        orders=[],lots=[],day='2026-11-01',available_minor=500000,holdings_minor=0,frozen_minor=0,waiting_minor=0),('alice','account-a'))
    p.set_available(True);app.processEvents()
    yield p,app
    p.questionnaire.reject();p.close();p.deleteLater();app.processEvents()


def test_browse_without_interview_until_explicit_personal_action(page):
    p,app=page;calls=[];p.requested.connect(lambda *args:calls.append(args))
    assert not p.questionnaire.isVisible() and not p.interview_events
    p.hide();p.show();app.processEvents()
    assert not p.questionnaire.isVisible() and not calls
    p.set_data(deepcopy(p.data),('alice','account-a2'));app.processEvents()
    assert not p.questionnaire.isVisible() and not p.interview_events
    p.products.select_buttons[1].click();assert p.products.currentRow()==1
    p.buy_amount.setText('100');p.buy.click();assert p.interview_events==['start'] and not calls
    p.compare.click();assert p.interview_events==['start','start'] and not calls
    p.edit_profile.click();assert p.questionnaire.isVisible() and not calls


def test_query_terms_from_the_selected_desktop_product(page, monkeypatch):
    from PySide6.QtWidgets import QDialog, QLineEdit, QPlainTextEdit, QPushButton
    p, app = page
    p.products.selectRow(2)
    answers = []
    def inspect(dialog):
        dialog.show()
        app.processEvents()
        question = dialog.findChild(QLineEdit)
        question.setText('周五赎回，周末能用钱吗？')
        next(b for b in dialog.findChildren(QPushButton) if b.text() == '查条款').click()
        answers.append(dialog.findChild(QPlainTextEdit).toPlainText())
        dialog.accept()
    monkeypatch.setattr(QDialog, 'exec', inspect)
    p.details.click()
    assert len(answers) == 1 and '5811225439' in answers[0] and '第21页' in answers[0]


def test_catalog_paging_preserves_product_identity_and_selection(page):
    p,app=page;p.questionnaire.reject();cards=p.products
    assert cards.rowCount()==len(PRODUCTS) and cards.box.count()==6
    cards.next.click();app.processEvents()
    assert cards.page==1 and cards.box.count()==min(len(PRODUCTS)-6,6)
    cards.select_buttons[9].click()
    assert cards.currentRow()==9 and PRODUCTS[9]['short_name'] in p.product_text.text()
    p.set_data(deepcopy(p.data),p.actor);app.processEvents()
    assert cards.currentRow()==9 and cards.page==1
    cards.previous.click();app.processEvents()
    assert cards.page==0 and cards.currentRow()==9  # Browsing does not change purchase selection.
    cards.select_buttons[0].click();assert cards.currentRow()==0


def test_two_step_form_requires_answers_and_emits_only_confirmation_request(page):
    from PySide6.QtWidgets import QLineEdit
    p,app=page;d=p.questionnaire;p.open_profile();calls=[];p.requested.connect(lambda *args:calls.append(args))
    d.next.click();assert d.pages.currentIndex()==0 and d.error.text()
    for key,value in FIELDS.items():
        w=p.fields[key]
        if isinstance(w,QLineEdit):w.setText(value)
        else:w.setCurrentIndex(w.findData(value))
    p.fields['budget'].setText('1e3');d.next.click();assert d.pages.currentIndex()==0
    p.fields['budget'].setText(FIELDS['budget']);d.next.click();assert d.pages.currentIndex()==1
    assert d.save.isVisible();d.save.click()
    assert calls==[('SAVE_WEALTH_PROFILE',FIELDS)] and not d.isVisible()
    assert not p.data['profile_valid']  # Server confirmation, not a click, changes saved state.
    p.set_available(False);app.processEvents();assert not d.isVisible()


def test_expired_profile_only_prompts_on_explicit_comparison(page):
    p,app=page;p.questionnaire.reject()
    data=deepcopy(p.data)
    data.update(profile_valid=True,profile=dict(recorded_at='2026-11-01T12:00:00+08:00',expires_on='2027-11-01',answers=ANSWERS))
    p.set_data(data,p.actor);app.processEvents();assert not p.questionnaire.isVisible()
    p.hide();p.show();app.processEvents();assert not p.questionnaire.isVisible()
    p.edit_profile.click();assert p.questionnaire.isVisible() and p.fields['budget'].text()=='20000.00'
    p.questionnaire.reject();data['profile_valid']=False;data['profile']['expires_on']='2026-10-31'
    before=len(p.interview_events)
    p.set_data(data,p.actor);app.processEvents();assert not p.questionnaire.isVisible() and len(p.interview_events)==before
    p.compare.click();assert len(p.interview_events)==before+1


def test_account_switch_closes_dialog_and_clears_draft(page):
    p,app=page;p.fields['budget'].setText('1234');data=deepcopy(p.data)
    p.set_data(data,('bob','account-b'))
    assert not p.questionnaire.isVisible() and p.fields['budget'].text()==''
    app.processEvents();assert not p.questionnaire.isVisible() and not p.interview_events
