"""Warm, restrained desktop palette for the four-area assistant workspace."""
STYLE = '''
QWidget {color:#29332e;background:#faf9f5;font-size:16px;}
QWidget#rail {background:#f4f3ed;border-right:1px solid #dfdfd5;}
QWidget#rail QLabel#brand {font-size:27px;font-weight:700;color:#284937;background:transparent;}
QWidget#rail QPushButton#navigation {font-size:18px;text-align:left;}
QWidget#recentList {background:transparent;}
QPushButton#recentHeading,QPushButton#recentThread {background:transparent;text-align:left;border:0;padding:7px 12px;color:#516153;}
QPushButton#recentHeading {font-weight:600;}
QPushButton#recentThread:hover,QPushButton#recentHeading:hover {background:#e2e8dd;}
QPushButton#accountTab {background:transparent;border:0;border-bottom:2px solid transparent;border-radius:0;padding:10px 16px;}
QPushButton#accountTab:checked {border-bottom:2px solid #285943;color:#285943;font-weight:600;}
QLabel#simulationTag,QLabel#pendingTag {border-radius:8px;background:#e4ecdf;color:#37573c;padding:3px 9px;}
QLabel#pendingTag {background:#fbefd8;color:#805719;}
QLabel#reviewAmount {font-size:44px;font-weight:700;color:#254937;}
QWidget#reviewParty {background:#f5f7ef;border:1px solid #dce4d6;border-radius:10px;}
QWidget#reviewParty QLabel {background:transparent;border:0;}
QLabel#reviewArrow {font-size:24px;color:#657c65;}
QLabel#reviewValue {font-size:17px;color:#283d32;}
QLabel#detailScope {color:#355840;font-size:15px;}
QPushButton#railCompose {background:#e2e9e2;color:#294938;border:0;text-align:left;padding:11px 15px;font-weight:600;border-radius:9px;}
QPushButton#railCompose:hover {background:#d4e1d6;}
QPushButton#railCompose:disabled {background:#d4ded7;color:#68776d;}
QWidget#rail QLabel {color:#293d31;}
QWidget#rail QLabel#muted,QWidget#rail QLabel#railFooter {color:#788078;}
QWidget#rail QPushButton#navigation {background:transparent;color:#48544c;padding:15px 12px;border:0;border-radius:10px;}
QWidget#rail QPushButton#navigation:hover {background:#e9ece4;}
QWidget#rail QPushButton#navigation:checked {background:#dce7d8;color:#284936;border:0;font-weight:600;}
QPushButton {background:#f6f8f3;color:#3b4940;border:1px solid #bac8b8;border-radius:8px;padding:10px 14px;}
QPushButton:hover {background:#e6eade;}
QPushButton:pressed,QPushButton:checked {background:#dbe7d7;border-color:#69856c;}
QPushButton:focus {border:2px solid #69856c;}
QPushButton#primary {background:#285641;color:white;border:1px solid #285641;font-weight:600;}
QPushButton#primary:hover {background:#336c53;}
QPushButton#primary:disabled,QPushButton:disabled {background:#efefe9;color:#a3a69f;}
QLabel#title {color:#263b2b;font-size:32px;font-weight:700;}
QLabel#sectionTitle {color:#304735;font-size:22px;font-weight:600;}
QLabel#statementMetric {font-size:29px;font-weight:600;color:#294c37;padding:3px 0;}
QLabel#assistantText,QLabel#streamReply {font-size:16px;color:#2e3a32;}
QLabel#muted,QLabel#speaker {color:#59675e;font-size:14px;}
QLabel#statementChartHeading {font-size:20px;font-weight:600;color:#233c32;}
QWidget#statementComposition,QWidget#statementTrend {background:#fffefb;border:1px solid #dce3d6;border-radius:12px;}
QWidget#statementComposition QLabel,QWidget#statementTrend QLabel {background:transparent;border:0;}
QLabel#welcomeTitle {font-size:38px;font-weight:600;color:#2f4935;padding:18px 0;}
QLabel#datasetHint {color:#6e7d6f;background:#eef0e8;border-radius:12px;padding:8px 16px;}
QLabel#status,QLabel#status[state="normal"] {color:#7d857b;background:transparent;padding:0;font-size:12px;}
QLabel#status[state="error"] {color:#9a4f37;background:#f7eee5;}
QFrame#assistantSpace {background:#faf9f5;border:0;border-radius:0;}
QFrame#assistantSpace QWidget {background:transparent;}
QFrame#assistantSpace QFrame#composer {background:#fffefb;border:1px solid #d8dcd0;border-radius:18px;}
QFrame#assistantSpace QPlainTextEdit {background:transparent;border:0;padding:10px;font-size:16px;}
QFrame#assistantSpace QPushButton#primary {background:#285641;color:white;}
QFrame#assistantSpace QPushButton#primary:hover {background:#336c53;}
QFrame#assistantSpace QPushButton#primary:disabled {background:#e9ede6;color:#788479;}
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
QHeaderView::section {background:#eef2e9;color:#526250;border:0;font-size:15px;padding:8px 6px;}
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
