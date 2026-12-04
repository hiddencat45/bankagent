"""Native charts draw trusted integers; floating point is only screen geometry."""
from datetime import date
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget, QSizePolicy, QToolTip
from desktop.client import money

GREEN, BLUE, ORANGE, GRID = '#43836b', '#6584ac', '#b57742', '#dce4de'


def amount(value):
    return ('−' if value < 0 else '') + money(abs(value))


class Plot(QWidget):
    def __init__(self, height):
        super().__init__()
        self.setMinimumWidth(0)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.hits = []

    def mouseMoveEvent(self, event):
        for rect, text in self.hits:
            if rect.contains(event.position()):
                QToolTip.showText(event.globalPosition().toPoint(), text, self)
                return
        QToolTip.hideText()

    def painter(self):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = self.font()
        font.setPixelSize(15)
        painter.setFont(font)
        painter.setPen(QColor('#36584b'))
        self.hits = []
        return painter


class BarChart(Plot):
    """Shared zero axis, signed bars and explicit missing values."""
    def __init__(self, rows=()):
        super().__init__(80)
        self.set_rows(rows)

    def set_rows(self, rows):
        self.rows = list(rows)
        self.bar_rects = []
        self.zero_x = 0
        self.setFixedHeight(max(70, 12 + 48 * len(self.rows)))
        self.setAccessibleDescription('\n'.join(r['label'] + '：' + r['text'] for r in self.rows))
        self.update()

    def paintEvent(self, event):
        p = self.painter()
        if not self.rows:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '当前范围没有可绘制的数据')
            return
        numbers = [r['value'] for r in self.rows if r['value'] is not None]
        low, high = min([0, *numbers]), max([0, *numbers])
        width = max(1, self.width() - 24)
        position = lambda value: 12 + (value - low) * width / max(1, high - low)
        self.zero_x = position(0)
        self.bar_rects = []
        for i, row in enumerate(self.rows):
            y = 6 + i * 48
            value_width = p.fontMetrics().horizontalAdvance(row['text']) + 12
            title = p.fontMetrics().elidedText(row['label'], Qt.TextElideMode.ElideRight,
                                               max(10, self.width() - value_width - 28))
            p.setPen(QColor('#36584b'))
            p.drawText(QRectF(12, y, self.width() - 24, 22), Qt.AlignmentFlag.AlignLeft, title)
            p.drawText(QRectF(12, y, self.width() - 24, 22), Qt.AlignmentFlag.AlignRight, row['text'])
            self.hits.append((QRectF(0, y, self.width(), 44), row['label'] + '\n' + row['text']))
            if row['value'] is None:
                continue
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(12, y + 32), QPointF(self.width() - 12, y + 32))
            end = position(row['value'])
            rect = QRectF(min(self.zero_x, end), y + 27, abs(end - self.zero_x), 10)
            self.bar_rects.append(rect)
            p.fillRect(rect, QColor(BLUE if row['value'] < 0 else GREEN))
            p.setPen(QPen(QColor('#64756c'), 1))
            p.drawLine(QPointF(self.zero_x, y + 24), QPointF(self.zero_x, y + 40))
            if row['value'] == 0:
                p.drawEllipse(QPointF(self.zero_x, y + 32), 3, 3)


class TrendChart(Plot):
    def __init__(self):
        super().__init__(190)
        self.points, self.net = [], False

    def set_data(self, points, net=False):
        self.points, self.net = points, net
        self.setAccessibleDescription('\n'.join(self.description(row) for row in points))
        self.update()

    @staticmethod
    def description(row):
        return (row['start'] + ' 至 ' + row['end'] + f" · {row['count']} 条记录\n"
                + '流入 ¥ ' + amount(row['inflow_minor']) + ' · 流出 ¥ ' + amount(row['outflow_minor'])
                + '\n净流入 ¥ ' + amount(row['cash_change_minor']))

    def paintEvent(self, event):
        p = self.painter()
        if not self.points or not any(r['count'] for r in self.points):
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '当前范围没有收支记录')
            return
        keys = [('cash_change_minor', BLUE)] if self.net else [('inflow_minor', GREEN), ('outflow_minor', ORANGE)]
        values = [r[key] for r in self.points for key, _ in keys]
        low, high = min([0, *values]), max([0, *values])
        left = min(92, p.fontMetrics().horizontalAdvance(amount(max(abs(low), high))) + 16)
        right, top, bottom = max(left + 1, self.width() - 14), 12, 150
        x = lambda i: (left + right) / 2 if len(self.points) == 1 else left + i * (right - left) / (len(self.points) - 1)
        y = lambda value: bottom - (value - low) * (bottom - top) / max(1, high - low)
        for value in sorted({low, 0, high}):
            yy = y(value)
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(left, yy), QPointF(right, yy))
            p.setPen(QColor('#64756c'))
            p.drawText(QRectF(0, yy - 8, left - 6, 18), Qt.AlignmentFlag.AlignRight, amount(value))
        for key, color in keys:
            p.setPen(QPen(QColor(color), 2))
            for i, row in enumerate(self.points):
                point = QPointF(x(i), y(row[key]))
                if i:
                    previous = self.points[i - 1]
                    p.drawLine(QPointF(x(i - 1), y(previous[key])), point)
                p.setBrush(QColor(color))
                p.drawEllipse(point, 2.5, 2.5)
        indices = sorted({0, len(self.points) - 1})
        for i in indices:
            p.setPen(QColor('#64756c'))
            label = self.points[i]['start'][5:]
            p.drawText(QRectF(max(left, min(x(i) - 25, right - 44)), 160, 50, 20), label)
        for i, row in enumerate(self.points):
            self.hits.append((QRectF(x(i) - max(5, (right - left) / len(self.points) / 2), top,
                                    max(10, (right - left) / len(self.points)), bottom - top), self.description(row)))


class TimelineChart(Plot):
    def __init__(self):
        super().__init__(286)
        self.nodes, self.deadline = [], None

    def set_data(self, nodes, deadline):
        self.nodes, self.deadline = nodes, deadline
        self.setAccessibleDescription('\n'.join(n['label'] + '：' + n['date'] for n in nodes))
        self.update()

    def paintEvent(self, event):
        p = self.painter()
        if not self.nodes:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '缺少可核验的日期链，请查看待核实项')
            return
        days = [date.fromisoformat(n['date']).toordinal() for n in self.nodes]
        deadline = date.fromisoformat(self.deadline).toordinal()
        low, high = min([*days, deadline]), max([*days, deadline])
        left, right = min(180, self.width() * .34), max(181, self.width() - 96)
        x = lambda value: left + (value - low) * max(1, right - left) / max(1, high - low)
        p.setPen(QPen(QColor(ORANGE), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x(deadline), 26), QPointF(x(deadline), 272))
        p.drawText(QRectF(0, 0, self.width(), 22), Qt.AlignmentFlag.AlignRight, '用钱日期 ' + self.deadline)
        for i, (node, day) in enumerate(zip(self.nodes, days)):
            yy = 44 + i * 29
            p.setPen(QColor('#36584b'))
            label = p.fontMetrics().elidedText(node['label'], Qt.TextElideMode.ElideRight, int(left - 12))
            p.drawText(QRectF(0, yy - 10, left - 10, 22), label)
            p.drawText(QRectF(self.width() - 90, yy - 10, 90, 22), Qt.AlignmentFlag.AlignRight, node['date'])
            p.setPen(QPen(QColor(GREEN), 2))
            if i:
                p.drawLine(QPointF(x(days[i - 1]), yy - 29), QPointF(x(day), yy))
            p.setBrush(QColor(GREEN if day < deadline else ORANGE))
            p.drawEllipse(QPointF(x(day), yy), 4, 4)
            self.hits.append((QRectF(0, yy - 14, self.width(), 28), node['label'] + '：' + node['date']))
