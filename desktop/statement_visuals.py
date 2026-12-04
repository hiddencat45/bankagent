"""Readable statement charts driven by complete, trusted query aggregates."""
import os
from copy import deepcopy

from PySide6.QtCore import Qt, Signal, QRectF, QPointF, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QPainterPath, QPen, QLinearGradient
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout,
                              QLabel, QPushButton, QSizePolicy)
from desktop.charts import Plot, BarChart, amount


class CompositionBars(BarChart):
    """Use a common percentage scale for non-negative category totals."""

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for i, button in enumerate(self.findChildren(QPushButton, 'categoryTarget')):
            button.setGeometry(0, 6+i*48, self.width(), 44)

    def paintEvent(self, event):
        total = sum(row['value'] for row in self.rows)
        if total <= 0 or any(row['value'] < 0 for row in self.rows) or self.width() < 260:
            return super().paintEvent(event)
        painter = self.painter()
        font = painter.font();font.setPixelSize(17);painter.setFont(font)
        metrics = painter.fontMetrics()
        left = max(metrics.horizontalAdvance(row['label']) for row in self.rows)+16
        right = self.width()-max(metrics.horizontalAdvance(row['text']) for row in self.rows)-18
        available = max(1, right-left)
        self.bar_rects = []
        self.zero_x = left
        for index,row in enumerate(self.rows):
            y = 6+index*48
            bounds = QRectF(2,y,self.width()-4,42)
            painter.setPen(QColor('#344b3b'))
            painter.drawText(bounds,Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter,row['label'])
            painter.drawText(bounds,Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,row['text'])
            track = QRectF(left,y+17,available,9)
            rect = QRectF(left,y+17,available*row['value']/total,9)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#e8ede5'))
            painter.drawRoundedRect(track,4,4)
            painter.setBrush(QColor(('#3d7054','#6c8c69','#93ab87')[min(index,2)]))
            painter.drawRoundedRect(rect,4,4)
            self.bar_rects.append(rect)
            self.hits.append((bounds,row['label']+' · '+row['text']))


class ConsumptionSeries(Plot):
    selected = Signal(dict)

    def __init__(self, points):
        super().__init__(185)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('净消费趋势，左右键选日期，回车查看明细')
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
        self.cumulative = cumulative
        self.active_index = None
        self.hits = []
        running = 0
        self.values = []
        for point in self.points:
            running += point['net_expense_minor']
            self.values.append(running if cumulative else point['net_expense_minor'])
        self.setAccessibleDescription('\n'.join(self.point_label(i) for i in range(len(self.points))))
        self.animation.stop()
        self.progress = 1.0
        if self.isVisible() and os.environ.get('BANKAGENT_REDUCED_MOTION') != '1':
            self.animation.start()
        self.update()

    def period(self, index):
        point = self.points[index]
        start = self.points[0]['start'] if self.cumulative else point['start']
        return {'start':start, 'end':point['end']}

    def point_label(self, index):
        dates = self.period(index)
        span = dates['start'][5:]
        if dates['start'] != dates['end']:
            span += ' – ' + dates['end'][5:]
        return span + '   ¥ ' + amount(self.values[index])

    def activate(self, index):
        self.active_index = index
        self.update()
        self.selected.emit(self.period(index))

    def keyPressEvent(self, event):
        if self.points and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            previous = self.active_index
            self.active_index = (0 if previous is None else max(0, min(len(self.points)-1,
                previous + (1 if event.key() == Qt.Key.Key_Right else -1))))
            self.update()
            event.accept()
        elif self.active_index is not None and event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Space):
            self.activate(self.active_index)
        else:
            super().keyPressEvent(event)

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
        right, top, bottom = max(left+1,self.width()-15), 35, self.height()-30
        x = lambda i:left+(right-left)*i/max(1,len(self.values)-1)
        y = lambda v:bottom-(v-low)*(bottom-top)/max(1,high-low)
        for value in sorted({low,0,(low+high)//2,high}):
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
            self.hits.append((QRectF(x(i)-span,top-5,max(8,span*2),bottom-top+10),self.point_label(i)))
        painter.restore()
        if self.active_index is not None:
            i = self.active_index
            xx, yy = x(i), y(self.values[i])
            painter.setPen(QPen(QColor('#789382'),1,Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(xx,yy),QPointF(xx,bottom))
            painter.setPen(QPen(QColor('#285943'),2))
            painter.setBrush(QColor('#ffffff'))
            painter.drawEllipse(QPointF(xx,yy),5,5)
            caption = self.point_label(i)
            width = painter.fontMetrics().horizontalAdvance(caption)+18
            badge = QRectF(max(0,min(self.width()-width,xx-width/2)),max(0,yy-37),width,27)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#285943'))
            painter.drawRoundedRect(badge,6,6)
            painter.setPen(QColor('#ffffff'))
            painter.drawText(badge,Qt.AlignmentFlag.AlignCenter,caption)
        ticks = range(len(self.points)) if (right-left) // max(1,len(self.points)-1) >= 55 else sorted({0,len(self.points)-1})
        for i in ticks:
            painter.setPen(QColor('#53634f'))
            painter.drawText(QRectF(max(0,min(x(i)-29,self.width()-58)),bottom+6,58,23),
                             Qt.AlignmentFlag.AlignCenter,self.points[i]['start'][5:])

    def mousePressEvent(self, event):
        for i,(rect,_) in enumerate(self.hits):
            if rect.contains(event.position()):
                self.activate(i)
                return
        super().mousePressEvent(event)


class StatementVisuals(QWidget):
    selected = Signal(dict)
    selection_cleared = Signal()

    def __init__(self, data, *, categories_only=False):
        super().__init__()
        self.data=deepcopy(data)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.columns=QBoxLayout(QBoxLayout.Direction.LeftToRight,self)
        self.columns.setContentsMargins(0,8,0,8);self.columns.setSpacing(22)
        left=QWidget();box=QVBoxLayout(left);box.setContentsMargins(14,12,14,12)
        if not categories_only:
            heading=QLabel('消费构成');heading.setObjectName('statementChartHeading');box.addWidget(heading)
        else:
            box.setContentsMargins(0,2,0,2)
        self.categories=CompositionBars();self.categories.setObjectName('categoryChart')
        groups=data.get('by_category',[])
        denominator=sum(row['amount_minor'] for row in groups)
        percentages=denominator>0 and all(row['amount_minor']>=0 for row in groups)
        self.categories.set_rows([{'label':row['category'],'value':row['amount_minor'],
            'text':'¥ '+amount(row['amount_minor'])+(f" · {row['amount_minor']*100/denominator:.1f}%" if percentages else '')} for row in groups])
        box.addWidget(self.categories);box.addStretch()
        left.setObjectName('inlineComposition' if categories_only else 'statementComposition')
        self.category_buttons=[]
        for index,row in enumerate(groups):
            button=QPushButton('',self.categories)
            button.setAccessibleName(row['category']+'消费明细')
            button.setToolTip(row['category']+'：¥ '+amount(row['amount_minor']))
            button.setObjectName('categoryTarget')
            button.setStyleSheet('QPushButton {background:transparent;border:0;border-radius:6px;} QPushButton:hover,QPushButton:focus {background:rgba(76,110,63,18);border:1px solid #a5b89b;}')
            button.clicked.connect(lambda checked=False,name=row['category']:self.select(categories=[name]))
            self.category_buttons.append(button)
        self.columns.addWidget(left,1)
        if categories_only:
            return
        right=QWidget();right.setObjectName('statementTrend');trend=QVBoxLayout(right);trend.setContentsMargins(16,12,16,12)
        controls=QHBoxLayout();title=QLabel('净消费趋势');title.setObjectName('statementChartHeading');controls.addWidget(title);controls.addStretch()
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
        self.columns.addWidget(right,1)

    def mode(self, cumulative):
        self.daily.setChecked(not cumulative);self.cumulative.setChecked(cumulative)
        self.series.set_mode(cumulative)
        self.selection_cleared.emit()

    def select(self, **changes):
        if 'categories' in changes and hasattr(self, 'series'):
            self.series.active_index = None
            self.series.update()
        filters={**self.data.get('filters',{}),'start':self.data['start'],'end':self.data['end'],
                 'offset':0,**changes}
        self.selected.emit(filters)

    def resizeEvent(self,event):
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if self.width()>=700 else QBoxLayout.Direction.TopToBottom)
        super().resizeEvent(event)
