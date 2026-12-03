from bankagent.banking.statement_files import parse_file
from test_personal_statements import client, upload, commit, query, CSV
from test_api_http import login


def test_clear_is_authenticated_scoped_versioned_and_replayable(tmp_path):
    with client(tmp_path) as api:
        auth = login(api)
        preview = upload(api, auth)
        imported = commit(api, auth, preview)
        data = query(api, auth)
        row = next(row for row in data['rows'] if row['merchant']=='中式餐厅')
        changed = api.post('/bank/statements/category', headers=auth,
            json={'record_id':row['record_id'],'category':'娱乐','merchant_rule':True}).json()
        ledger = api.app.state.service.statement_ledger
        ledger.import_batch('other','other',parse_file('other.csv',CSV),confirm=True)
        assert api.delete('/bank/statements').status_code in (401,403)
        response = api.delete('/bank/statements', headers=auth)
        assert response.status_code == 200
        result = response.json()
        assert result == {'deleted':5,'version':changed['version']+1}
        assert query(api, auth)['count'] == 0
        assert len(ledger.read('other','other')[1]) == 5
        assert api.delete('/bank/statements',headers=auth).json() == {'deleted':0,'version':result['version']}
        assert api.get('/bank/statements',headers=auth).json()['imports'] == []
        assert api.post('/bank/statements/confirm',headers=auth,
                        json={'preview_id':preview['preview_id']}).status_code == 409
        # A removed personal rule must not silently reappear on reimport.
        commit(api, auth, upload(api, auth))
        assert query(api, auth,categories=['娱乐'])['count'] == 0


def test_clear_ui_requires_explicit_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication, QMessageBox
    from desktop.statement_page import StatementPage
    app = QApplication.instance() or QApplication([])
    with client(tmp_path) as api:
        auth = login(api)
        commit(api, auth, upload(api, auth))
        page = StatementPage()
        page.show_data({'overview':api.get('/bank/statements',headers=auth).json(), 'analysis':query(api,auth)})
        page.set_available(True)
        deleted = []
        page.clear_requested.connect(lambda:deleted.append(api.delete('/bank/statements',headers=auth).json()))
        try:
            monkeypatch.setattr(QMessageBox, 'question', lambda *args:QMessageBox.StandardButton.No)
            page.clear_all.click()
            assert deleted == [] and query(api,auth)['count'] == 5
            monkeypatch.setattr(QMessageBox, 'question', lambda *args:QMessageBox.StandardButton.Yes)
            page.clear_all.click()
            assert deleted[0]['deleted'] == 5 and query(api,auth)['count'] == 0
            page.show_data({'overview':api.get('/bank/statements',headers=auth).json(), 'analysis':query(api,auth)})
            assert page.clear_all.isEnabled()  # Rules may remain after deleting the last batch.
            page.clear_all.click()
            assert len(deleted) == 2
        finally:
            page.close(); page.deleteLater(); app.processEvents()
