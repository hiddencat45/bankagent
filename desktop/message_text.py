"""Small, escaped reply typography; no HTML, links or images from the model."""
import re
from html import escape

from PySide6.QtCore import Qt


MARKUP = re.compile(r'(?m)^(?:#{1,3}\s|[-*]\s)|\*\*[^*\n]+\*\*|`[^`\n]+`')


def set_reply_text(label, text):
    label.setAccessibleDescription(text)
    if not MARKUP.search(text):
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        return
    lines = []
    for line in text.split('\n'):
        heading = re.match(r'^#{1,3}\s+(.+)',line)
        line = heading[1] if heading else re.sub(r'^[-*]\s+','• ',line)
        line = escape(line)
        line = re.sub(r'\*\*([^*]+)\*\*',r'<b>\1</b>',line)
        line = re.sub(r'`([^`]+)`',r'<span style="font-family:monospace">\1</span>',line)
        if heading:
            line = '<span style="font-weight:600;font-size:17px">'+line+'</span>'
        lines.append(line)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setText('<br>'.join(lines))
