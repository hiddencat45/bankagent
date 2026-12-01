from bankagent.banking.wealth_contracts import CONTRACTS


def test_pdf_page_html_and_unverified_bytes(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication, QTextEdit
    from desktop import contract_reader as reader
    app = QApplication.instance() or QApplication([])
    code = '5811224149'
    url = CONTRACTS[code]['source']
    dialog = reader.ContractReader(code,url,'第22页')
    assert dialog.page_number.value()==22 and not dialog.image.pixmap().isNull()
    dialog.page_number.setValue(21)
    assert not dialog.image.pixmap().isNull()
    dialog.reject()
    html = reader.ContractReader('2119987003A',CONTRACTS['2119987003A']['source'],'')
    assert '赎回' in html.findChild(QTextEdit).toPlainText()
    html.reject()
    monkeypatch.setattr(reader,'SNAPSHOTS',tmp_path)
    (tmp_path/(code+'.pdf')).write_bytes(b'changed')
    wrong = reader.ContractReader(code,url,'第22页')
    assert wrong.pdf is None and '不一致' in wrong.status.text()
    wrong.reject()
