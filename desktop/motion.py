"""Brief native feedback, independent of query execution and streaming cadence."""
import os
from PySide6.QtCore import QPropertyAnimation, QEasingCurve
from PySide6.QtWidgets import QGraphicsOpacityEffect


def fade_in(widget):
    if os.environ.get('BANKAGENT_REDUCED_MOTION') == '1':
        return
    effect=QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    animation=QPropertyAnimation(effect,b'opacity',widget)
    animation.setDuration(150)
    animation.setStartValue(.5);animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    widget._arrival_animation=animation
    animation.finished.connect(lambda:widget.setGraphicsEffect(None))
    animation.start()
