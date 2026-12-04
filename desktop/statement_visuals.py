"""Readable statement charts driven by complete, trusted query aggregates."""
import os
from copy import deepcopy

from PySide6.QtCore import Qt, Signal, QRectF, QPointF, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QPainterPath, QPen, QLinearGradient
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout,
                              QLabel, QPushButton, QSizePolicy)
from desktop.charts import Plot, BarChart, amount


class ConsumptionSeries(Plot):
    selected = Signal(dict)

    def __init__(self, points):
        super().__init__(230)
        self.points = deepcopy(points)
        self.values = []
        self.progress = 1.0
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(420)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self.animate)
        self.set_mode(False)

    def animate(self, value):
        self.progress = value
        self.update()

    def set_mode(self, cumulative):
        running = 0
        self.values = []
        for point in self.points:
            running += point['net_expense_minor']
            self.values.append(running if cumulative else point['net_expense_minor'])
        self.setAccessibleDescription('\n'.join(p['start']+'：¥ '+amount(v)
            for p,v in zip(self.points,self.values)))
        self.animation.stop()
        self.progress = 1.0
        if self.isVisible() and os.environ.get('BANKAGENT_REDUCED_MOTION') != '1':
            self.animation.start()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, '_revealed', False):
            self._revealed = True
            if os.environ.get('BANKAGENT_REDUCED_MOTION') != '1':
                self.animation.start()

    def paintEvent(self, event):
        painter = self.painter()
        if not self.values:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '暂无消费记录')
            return
        low, high = min(0,min(self.values)), max(0,max(self.values))
        font = painter.font(); font.setPixelSize(14); painter.setFont(font)
        left = max(painter.fontMetrics().horizontalAdvance('¥ '+amount(v)) for v in (low,high)) + 14
        right, top, bottom = max(left+1,self.width()-12), 20, self.height()-36
        x = lambda i:left+(right-left)*i/max(1,len(self.values)-1)
        y = lambda v:bottom-(v-low)*(bottom-top)/max(1,high-low)
        for value in sorted({low,0,high}):
            yy=y(value)
            painter.setPen(QPen(QColor('#dfe5da'),1))
            painter.drawLine(QPointF(left,yy),QPointF(right,yy))
            painter.setPen(QColor('#53634f'))
            painter.drawText(QRectF(0,yy-10,left-8,22),Qt.AlignmentFlag.AlignRight,'¥ '+amount(value))
        line=QPainterPath();line.moveTo(x(0),y(self.values[0]))
        for i,value in enumerate(self.values[1:],1):line.lineTo(x(i),y(value))
        area=QPainterPath(line);area.lineTo(x(len(self.values)-1),y(0));area.lineTo(x(0),y(0));area.closeSubpath()
        gradient=QLinearGradient(0,top,0,bottom)
        gradient.setColorAt(0,QColor('#d4e2ca'));gradient.setColorAt(1,QColor('#f7f8f3'))
        painter.save()
        painter.setClipRect(QRectF(left-4,top-5,(right-left+9)*self.progress,bottom-top+10))
        painter.fillPath(area,gradient)
        painter.setPen(QPen(QColor('#59784e'),2.3));painter.drawPath(line)
        painter.setOpacity(1)
        self.hits=[]
        for i,(point,value) in enumerate(zip(self.points,self.values)):
            painter.setBrush(QColor('#59784e'));painter.drawEllipse(QPointF(x(i),y(value)),3,3)
            span=(right-left)/(2*max(1,len(self.points)-1))
            self.hits.append((QRectF(x(i)-span,top,span*2,bottom-top),
                              point['start']+' 至 '+point['end']+'\n¥ '+amount(value)))
        painter.restore()
        for i in sorted({0,len(self.points)-1}):
            painter.setPen(QColor('#53634f'))
            painter.drawText(QRectF(max(left,min(x(i)-24,right-55)),bottom+10,58,23),
                             Qt.AlignmentFlag.AlignCenter,self.points[i]['start'][5:])

    def mousePressEvent(self, event):
        for i,(rect,_) in enumerate(self.hits):
            if rect.contains(event.position()):
                self.selected.emit(self.points[i]);return
        super().mousePressEvent(event)


class StatementVisuals(QWidget):
    selected = Signal(dict)

    def __init__(self, data, *, conversation=False):
        super().__init__()
        self.data=deepcopy(data)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.columns=QBoxLayout(QBoxLayout.Direction.LeftToRight,self)
        self.columns.setContentsMargins(0,8,0,8);self.columns.setSpacing(22)
        left=QWidget();box=QVBoxLayout(left);box.setContentsMargins(14,12,14,12)
        heading=QLabel('消费构成');heading.setObjectName('statementChartHeading');box.addWidget(heading)
        self.categories=BarChart();self.categories.setObjectName('categoryChart')
        groups=data.get('by_category',[])
        denominator=sum(row['amount_minor'] for row in groups)
        percentages=denominator>0 and all(row['amount_minor']>=0 for row in groups)
        self.categories.set_rows([{'label':row['category'],'value':row['amount_minor'],
            'text':'¥ '+amount(row['amount_minor'])+(f" · {row['amount_minor']*100/denominator:.1f}%" if percentages else '')} for row in groups])
        box.addWidget(self.categories);box.addStretch()
        left.setObjectName('statementComposition')
        self.category_buttons=[]
        for index,row in enumerate(groups):
            button=QPushButton('',self.categories)
            button.setAccessibleName(row['category']+'消费明细')
            button.setToolTip(row['category']+'：¥ '+amount(row['amount_minor']))
            button.setObjectName('categoryTarget')
            button.setStyleSheet('QPushButton {background:transparent;border:0;border-radius:6px;} QPushButton:hover,QPushButton:focus {background:rgba(76,110,63,18);border:1px solid #a5b89b;}')
            button.clicked.connect(lambda checked=False,name=row['category']:self.select(categories=[name]))
            self.category_buttons.append(button)
        right=QWidget();trend=QVBoxLayout(right);trend.setContentsMargins(0,12,0,12)
        controls=QHBoxLayout();title=QLabel('净消费节奏');title.setObjectName('statementChartHeading');controls.addWidget(title);controls.addStretch()
        step=(data.get('cash_trend') or {}).get('bucket_days',1)
        self.daily=QPushButton('逐日' if step==1 else '分段');self.daily.setCheckable(True);self.daily.setChecked(True)
        self.cumulative=QPushButton('累计');self.cumulative.setObjectName('cumulativeConsumption');self.cumulative.setCheckable(True)
        for button in (self.daily,self.cumulative):controls.addWidget(button)
        trend.addLayout(controls)
        points = (data.get('cash_trend') or {}).get('points', [])
        self.series = ConsumptionSeries(points if data.get('count') != 0 else [])
        trend.addWidget(self.series);trend.addStretch()
        self.daily.clicked.connect(lambda:self.mode(False));self.cumulative.clicked.connect(lambda:self.mode(True))
        self.series.selected.connect(lambda point:self.select(start=point['start'],end=point['end']))
        self.columns.addWidget(left,1)
        self.columns.addWidget(right,1)
        self.conversation = conversation
        if conversation:
            right.hide()
            toggle = QPushButton('查看消费趋势')
            toggle.setObjectName('reportLink')
            toggle.setCheckable(True)
            toggle.toggled.connect(right.setVisible)
            toggle.toggled.connect(lambda shown: toggle.setText('收起趋势' if shown else '查看消费趋势'))
            box.insertWidget(box.indexOf(self.categories) + 1, toggle, 0, Qt.AlignmentFlag.AlignLeft)
            self.trend_toggle = toggle

    def mode(self, cumulative):
        self.daily.setChecked(not cumulative);self.cumulative.setChecked(cumulative)
        self.series.set_mode(cumulative)

    def select(self, **changes):
        filters={**self.data.get('filters',{}),'start':self.data['start'],'end':self.data['end'],
                 'offset':0,**changes}
        self.selected.emit(filters)

    def resizeEvent(self,event):
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if self.width()>=700 and not self.conversation else QBoxLayout.Direction.TopToBottom)
        for index,button in enumerate(self.category_buttons):
            button.setGeometry(0,6+index*48,self.categories.width(),44)
        super().resizeEvent(event)
