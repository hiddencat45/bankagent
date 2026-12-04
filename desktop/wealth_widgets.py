"""Native wealth cards and a nonblocking, explicitly confirmed onboarding form."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,
    QDialog,QLineEdit,QComboBox,QFormLayout,QStackedWidget,QScrollArea,QSizePolicy)
from desktop.theme import STYLE

WEALTH_STYLE='''
QWidget {font-family:"Microsoft YaHei";font-size:16px;}
QLabel#title {font-size:32px;font-weight:700;color:#263b2b;}
QLabel#wealthSection {font-size:24px;font-weight:600;color:#173e30;}
QLabel#wealthMetric {font-size:16px;font-weight:600;color:#254937;}
QWidget#wealthMetricGroup {background:transparent;}
QFrame#wealthTrial {background:#fff6e7;border:1px solid #e6d4b3;border-radius:12px;}
QFrame#wealthTrial QLabel {background:transparent;color:#7b542a;}
QPushButton#wealthDisclosure {text-align:left;background:#f3f6f1;padding:12px;border-radius:8px;}
QPushButton#wealthSectionTab {background:transparent;border:0;border-bottom:2px solid transparent;border-radius:0;padding:10px 14px;font-size:16px;}
QPushButton#wealthSectionTab:checked {border-bottom:2px solid #285943;color:#285943;font-weight:600;}
QFrame#comparisonMatrix {background:#fffefb;border:1px solid #d5ded2;border-radius:14px;}
QFrame#comparisonMatrix QLabel {background:transparent;}
QLabel#matrixCaption,QLabel#matrixValue,QLabel#matrixKey,QLabel#matrixProduct {padding:8px 4px;border-bottom:1px solid #e1e6db;}
QLabel#matrixCaption {color:#57655b;}
QLabel#matrixValue {font-size:17px;color:#243b30;}
QLabel#matrixProduct,QLabel#matrixKey {font-size:21px;font-weight:600;color:#254937;}
QFrame#comparisonMatrix QLabel[band="true"] {background:#f1f4ec;}
QTextBrowser {background:transparent;border:0;font-size:13px;padding:4px;}
QFrame#wealthPanel {background:white;border:1px solid #e0e8e2;border-radius:14px;}
QFrame#wealthPanel QLabel {background:transparent;}
QFrame#wealthHero {background:#184f40;border-radius:14px;}
QFrame#wealthHero QLabel {background:transparent;color:white;}
QLabel#wealthCaption {color:#566a5d;font-size:13px;}
QLabel#wealthNumber {font-size:26px;font-weight:600;}
QLabel#wealthYield {color:#ad5835;font-size:32px;font-weight:600;}
QLabel#wealthName {font-size:18px;font-weight:600;}
QLabel#wealthTag {background:#eaf3ec;color:#336751;border-radius:5px;padding:4px 8px;font-size:12px;}
QLabel#wealthHint {color:#667b70;font-size:13px;}
QFrame#wealthProduct {background:white;border:1px solid #dfe7e1;border-radius:14px;}
QFrame#wealthProduct[selected="true"] {background:#f2f8f3;border:2px solid #398264;}
QFrame#wealthProduct QLabel {background:transparent;}
QTabWidget::pane {border:0;}
QTabBar::tab {background:transparent;color:#75867d;padding:12px 18px;margin-right:12px;border-bottom:2px solid transparent;}
QTabBar::tab:selected {color:#195a43;border-bottom:2px solid #287453;font-weight:600;}
QDialog QPushButton#quietAction {color:#3c6756;background:transparent;}
QDialog QPushButton#quietAction:hover {background:#e5eee7;}
'''


def text(value,name=''):
    w=QLabel(value);w.setWordWrap(True);w.setTextFormat(Qt.TextFormat.PlainText)
    if name:w.setObjectName(name)
    return w


class ProfileDialog(QDialog):
    submitted=Signal(dict)
    def __init__(self,parent):
        super().__init__(parent);self.setWindowTitle('了解你的理财需求');self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setStyleSheet(STYLE+WEALTH_STYLE);self.resize(620,650)
        outer=QVBoxLayout(self);outer.setContentsMargins(28,24,28,24);outer.setSpacing(14)
        outer.addWidget(text('查看和修改理财需求','title'))
        outer.addWidget(text('修改后先核对再保存。明确日期优先；修改相对天数会清除原日期。仅模拟需求筛选。','wealthHint'))
        self.progress=text('','wealthTag');outer.addWidget(self.progress)
        self.pages=QStackedWidget();self.fields={}
        definitions=[[
            ('budget','计划投入多少（元）',None),('free_cash','扣除必要支出和备用金后的闲钱（元）',None),
            ('horizon_days','最早多久后会用到这笔钱（天）',None),
            ('purpose','这笔钱的用途',['闲置资金','必要支出']),('liquidity','到账要求',['可等待','当天到账','固定日期']),
            ('need_on','明确用钱日期（YYYY-MM-DD，可选）',None),
            ('early_redemption','固定日期时能否提前赎回',['可以','不可以','不确定']),
            ('reserve','是否已预留必要支出和备用金',['已预留','未预留','不确定'])],
            [('loss','能否承受本金亏损',['不能亏损','仅低风险','接受小幅亏损','接受波动','不确定']),('income','收入状况',['稳定','不稳定','不确定']),
             ('debt','还款与资金来源',['无压力','有还款压力','借款理财']),('experience','非保本理财经验',['无经验','有经验']),
             ('impact','亏损或延期会影响生活或还款吗',['会','不会','不确定']),
             ('loss_acceptance','仅低风险时，是否接受本金亏损',['可以','不可以','不确定']),
             ('priority','比较偏好（可选）',['综合比较','风险优先','费用优先','流动性优先'])]]
        self.groups=[]
        for questions in definitions:
            page=QWidget();form=QFormLayout(page);form.setVerticalSpacing(8)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows);self.groups.append([q[0] for q in questions])
            for key,title,options in questions:
                w=QComboBox() if options else QLineEdit();w.setAccessibleName(title)
                if options:
                    w.addItem('请选择',None)
                    for option in options:w.addItem(option,option)
                else:w.setMaxLength(12);w.setPlaceholderText('请填写')
                self.fields[key]=w;form.addRow(title,w)
            scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(page);self.pages.addWidget(scroll)
        self.fields['horizon_days'].textEdited.connect(lambda _:self.fields['need_on'].clear())
        outer.addWidget(self.pages,1);self.error=text('','error');outer.addWidget(self.error)
        row=QHBoxLayout();self.later=QPushButton('稍后填写');self.later.setObjectName('quietAction');self.later.clicked.connect(self.reject);row.addWidget(self.later);row.addStretch()
        self.back=QPushButton('上一步');self.back.setObjectName('quietAction');self.back.clicked.connect(lambda:self.step(0));row.addWidget(self.back)
        self.next=QPushButton('下一步');self.next.setObjectName('primary');self.next.clicked.connect(self.advance);row.addWidget(self.next)
        self.save=QPushButton('核对我的需求');self.save.setObjectName('primary');self.save.clicked.connect(self.submit);row.addWidget(self.save)
        outer.addLayout(row);self.step(0)

    def values(self):
        from bankagent.banking.wealth import PROFILE_OPTIONAL
        values={k:(w.text().strip() if isinstance(w,QLineEdit) else w.currentData()) for k,w in self.fields.items()}
        values['priority'] = values['priority'] or '综合比较'
        return {k:v for k,v in values.items() if v or k not in PROFILE_OPTIONAL}

    def step(self,index):
        self.pages.setCurrentIndex(index);self.progress.setText(['01 / 02   资金安排','02 / 02   风险偏好'][index])
        self.back.setVisible(index==1);self.next.setVisible(index==0);self.save.setVisible(index==1);self.error.clear()

    def validate(self,keys):
        import re
        values=self.values()
        from bankagent.banking.wealth import PROFILE_OPTIONAL
        for k in keys:
            if k in PROFILE_OPTIONAL:continue
            if not values.get(k):
                self.error.setText('请填写：'+self.fields[k].accessibleName());self.fields[k].setFocus();return False
        if 'budget' in keys:
            from decimal import Decimal,InvalidOperation
            try:
                amounts=[Decimal(values[k]) for k in ('budget','free_cash')]
                valid=all(re.fullmatch(r'[0-9]+(?:\.[0-9]{1,2})?',values[k]) for k in ('budget','free_cash'))
                valid=valid and all(v.is_finite() and 0<=v<=10**8 and v==v.quantize(Decimal('.01')) for v in amounts)
                valid=valid and amounts[0]>0 and values['horizon_days'].isascii() and values['horizon_days'].isdigit() and 1<=int(values['horizon_days'])<=3650
            except (InvalidOperation,ValueError):valid=False
            if not valid:self.error.setText('金额最多两位小数，预算需大于0；天数请填1至3650的整数。');return False
            if values.get('need_on'):
                from datetime import date
                try:valid=date.fromisoformat(values['need_on']).isoformat()==values['need_on']
                except ValueError:valid=False
                if not valid:self.error.setText('日期请填写为YYYY-MM-DD。');return False
        return True

    def advance(self):
        if self.validate(self.groups[0]):self.step(1)

    def submit(self):
        if not self.validate(self.groups[0]):self.step(0);self.validate(self.groups[0]);return
        if self.validate(self.groups[1]):
            values=self.values();self.accept();self.submitted.emit(values)

    def open(self):
        self.step(0)
        available=self.screen().availableGeometry();self.resize(min(620,available.width()-40),min(700,available.height()-60))
        super().open()
