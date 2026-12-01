"""Offline viewer of the exact reviewed bytes for a catalog share."""
import hashlib
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap, QTextDocument
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSpinBox, QTextEdit, QVBoxLayout)

from bankagent.banking.wealth_contracts import CONTRACTS


SNAPSHOTS = Path(__file__).resolve().parents[1] / 'docs/evidence/wealth-contracts-20261130'


class ContractReader(QDialog):
    def __init__(self, code, source, locator, parent=None, version=None):
        super().__init__(parent)
        self.setWindowTitle('本地合同原文 · ' + code)
        self.resize(900, 740)
        self.pdf = None
        layout = QVBoxLayout(self)
        doc = CONTRACTS.get(code)
        if not doc or doc['source'] != source or (version is not None and doc['version'] != version):
            layout.addWidget(QLabel('资料来源与当前份额不一致。'))
            return
        layout.addWidget(QLabel(f"{doc['channel']} · {code} · {doc['version_label']} {doc['version']}"))
        self.status = QLabel()
        layout.addWidget(self.status)
        try:
            path, = [p for p in (SNAPSHOTS/(code+'.pdf'), SNAPSHOTS/(code+'.html')) if p.is_file()]
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != doc['sha256']:
                raise ValueError('版本不一致')
        except (ValueError, OSError):
            self.status.setText('本地文件缺失或与知识库版本不一致。请使用对应份额的官方原文链接。')
            return
        self.status.setText('已核对合同版本' + ('　引用位置：' + locator if locator else ''))
        if path.suffix == '.html':
            # Convert the saved HTML to static text; external resources are unnecessary.
            document = QTextDocument()
            document.setHtml(raw.decode('utf-8-sig'))
            view = QTextEdit()
            view.setReadOnly(True)
            view.setPlainText(document.toPlainText())
            layout.addWidget(view)
            return
        import pypdfium2 as pdfium
        self.pdf = pdfium.PdfDocument(raw)
        controls = QHBoxLayout()
        controls.addWidget(QLabel('页码'))
        self.page_number = QSpinBox()
        self.page_number.setRange(1,len(self.pdf))
        controls.addWidget(self.page_number)
        controls.addWidget(QLabel(f'共 {len(self.pdf)} 页'))
        controls.addStretch()
        layout.addLayout(controls)
        scroll = QScrollArea()
        self.image = QLabel()
        scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        scroll.setWidget(self.image)
        layout.addWidget(scroll)
        page = re.search(r'第\s*(\d+)', locator)
        if page and int(page[1]) > len(self.pdf):
            self.status.setText('引用页码超出本文件页数，请核对来源。')
        else:
            self.page_number.setValue(int(page[1]) if page else 1)
        self.page_number.valueChanged.connect(self.render_page)
        self.render_page(self.page_number.value())

    def render_page(self, number):
        import pypdfium2 as pdfium
        page = self.pdf[number-1]
        try:
            bitmap = page.render(scale=1.45, force_bitmap_format=pdfium.raw.FPDFBitmap_BGR, rev_byteorder=True)
            try:
                image = QImage(memoryview(bitmap.buffer),bitmap.width,bitmap.height,bitmap.stride,QImage.Format.Format_RGB888)
                self.image.setPixmap(QPixmap.fromImage(image.copy()))
                self.image.adjustSize()
            finally:
                bitmap.close()
        finally:
            page.close()

    def done(self, result):
        if self.pdf is not None:
            self.pdf.close()
            self.pdf = None
        super().done(result)


def local_contract_button(code, source, locator='', caption='查看本地合同', version=None):
    button = QPushButton(caption)
    def open_contract():
        dialog = ContractReader(code,source,locator,button,version)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
    button.clicked.connect(open_contract)
    return button
