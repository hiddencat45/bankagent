"""Warm, restrained desktop palette for the four-area assistant workspace."""
STYLE = '''
QWidget {color:#29332e;background:#faf9f5;font-size:14px;}
QWidget#rail {background:#f4f3ed;border-right:1px solid #dfdfd5;}
QPushButton#railCompose {background:#e2e9e2;color:#294938;border:0;text-align:left;padding:11px 15px;font-weight:600;border-radius:9px;}
QPushButton#railCompose:hover {background:#d4e1d6;}
QPushButton#railCompose:disabled {background:#d4ded7;color:#68776d;}
QWidget#rail QLabel {color:#293d31;}
QWidget#rail QLabel#muted,QWidget#rail QLabel#railFooter {color:#788078;}
QWidget#rail QPushButton#navigation {background:transparent;color:#48544c;padding:15px 12px;border:0;border-radius:10px;}
QWidget#rail QPushButton#navigation:hover {background:#e9ece4;}
QWidget#rail QPushButton#navigation:checked {background:#e2e7dd;color:#304b39;border:0;font-weight:600;}
QPushButton {background:#fffefa;color:#343f38;border:1px solid #d7dad2;border-radius:5px;padding:10px 14px;}
QPushButton:hover {background:#e6eade;}
QPushButton:pressed,QPushButton:checked {background:#dbe7d7;border-color:#69856c;}
QPushButton:focus {border:2px solid #69856c;}
QPushButton#primary {background:#708574;color:white;}
QPushButton#primary:hover {background:#5c7361;}
QPushButton#primary:disabled,QPushButton:disabled {background:#efefe9;color:#a3a69f;}
QLabel#title {color:#283d2d;font-size:27px;font-weight:600;}
QLabel#sectionTitle {color:#374c3c;font-size:17px;font-weight:600;}
QLabel#statementMetric {font-size:27px;font-weight:600;color:#35483b;padding:5px 0;}
QLabel#assistantText,QLabel#streamReply {font-size:16px;color:#2e3a32;}
QLabel#muted,QLabel#speaker {color:#59675e;font-size:14px;}
QLabel#statementChartHeading {font-size:18px;font-weight:600;color:#233c32;}
QWidget#statementComposition {background:#f0f3eb;border-radius:14px;}
QLabel#welcomeTitle {font-size:30px;font-weight:600;color:#2f4935;padding:18px 0;}
QLabel#datasetHint {color:#6e7d6f;background:#eef0e8;border-radius:12px;padding:8px 16px;}
QLabel#status,QLabel#status[state="normal"] {color:#7d857b;background:transparent;padding:0;font-size:12px;}
QLabel#status[state="error"] {color:#9a4f37;background:#f7eee5;}
QFrame#assistantSpace {background:#faf9f5;border:0;border-radius:0;}
QFrame#assistantSpace QWidget {background:transparent;}
QFrame#assistantSpace QFrame#composer {background:#fffefb;border:1px solid #d8dcd0;border-radius:18px;}
QFrame#assistantSpace QPlainTextEdit {background:transparent;border:0;padding:10px;font-size:16px;}
QFrame#assistantSpace QPushButton#primary {background:#708574;color:white;}
QFrame#assistantSpace QPushButton#primary:hover {background:#5c7361;}
QFrame#assistantSpace QPushButton#suggestion {background:transparent;border:1px solid #e0e2d8;color:#53634f;border-radius:12px;}
QFrame#assistantSpace QLabel#datasetHint {color:#6e7d6f;background:#eef0e8;border-radius:12px;padding:8px 16px;}
QPushButton#suggestion {background:transparent;border:1px solid #e0e2d8;color:#53634f;border-radius:12px;}
QGroupBox {background:#fffefb;border:1px solid #e8e9e1;border-radius:12px;}
QGroupBox QLabel,QGroupBox QWidget {background:#fffefb;}
QLineEdit,QComboBox,QDateEdit {background:#fffefb;border:1px solid #dce0d3;border-radius:8px;color:#354334;}
QLineEdit:focus,QComboBox:focus,QDateEdit:focus {border:1px solid #8e9f88;}
QTableWidget,QListWidget {background:#fffefb;border:0;gridline-color:transparent;selection-background-color:#e5eadf;selection-color:#2e4230;}
QTableWidget QWidget,QTableWidget QLabel {background:transparent;}
QTableWidget::item {border-bottom:1px solid #eeeee6;padding:6px;}
QTableWidget::item:selected {background:#e5eadf;color:#2e4230;}
QHeaderView::section {background:#f4f5ee;color:#7c8476;border:0;padding:10px 6px;}
QProgressBar {background:#eeeee7;border:0;border-radius:3px;}
QProgressBar::chunk {background:#8a9b82;border-radius:3px;}
QFrame#ledgerSummary {background:#eef1e7;border-image:none;border:0;}
QLabel#ledgerTotal {color:#42573c;}
QPushButton#ledgerAccount {background:transparent;border:0;color:#596750;}
QPushButton#quietAction {background:#f6f8f3;color:#425b44;border:1px solid #bac8b8;}
QPushButton#quietAction:hover {background:#e6eade;border-color:#69856c;}
QPushButton#quietAction:pressed,QPushButton#quietAction:checked {background:#dbe7d7;}
QPushButton#quietAction:disabled {background:#efefe9;color:#90968d;border-color:#d9ded5;}
QScrollBar::handle:vertical {background:#ccd2c4;border-radius:4px;}
QScrollArea {background:transparent;border:0;}
QTabWidget::pane {border:0;background:transparent;}
QTabBar::tab {background:transparent;color:#788078;padding:8px 14px;border:0;}
QTabBar::tab:selected {color:#304b39;border-bottom:2px solid #708574;}
QPushButton#statementFollowup {background:#f6f8f3;text-align:left;color:#425b44;border:1px solid #bac8b8;padding:8px 12px;}
'''
