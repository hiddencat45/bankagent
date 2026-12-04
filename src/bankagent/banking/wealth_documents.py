"""Import public product documents, retaining page and exact product provenance."""
from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata


class _DocumentHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'nav'}:
            self.hidden += 1
        if tag in {'p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3'}:
            self.parts.append('\n')
        if tag in {'td', 'th'}:
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in {'script', 'style', 'nav'}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {'p', 'div', 'tr', 'li', 'h1', 'h2', 'h3'}:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


@dataclass(frozen=True)
class DocumentScope:
    product_code: str
    channel: str
    version: str
    source: str
    sha256: str

    @classmethod
    def from_contract(cls, code, contract):
        return cls(code, *(contract[key] for key in ('channel', 'version', 'source', 'sha256')))

    def key(self):
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)


def clean_text(text):
    text = unicodedata.normalize('NFC', text).replace('\x00', '').replace('\u200b', '')
    lines = [re.sub(r'[\t \u00a0]+', ' ', line).strip() for line in text.splitlines()]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def split_text(text, size=360, overlap=60):
    """Character-bounded windows, preferring sentence ends and retaining overlap."""
    if not 0 <= overlap < size // 2:
        raise ValueError('切块重叠必须小于块长的一半')
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundary = max(text.rfind(mark, start + size // 2, end) for mark in '\n。；')
            if boundary >= 0:
                end = boundary + 1
        if chunk := text[start:end].strip():
            yield chunk
        if end == len(text):
            break
        start = end - overlap


def read_pages(path):
    path = Path(path)
    if path.suffix.lower() == '.pdf':
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError('暂不导入加密 PDF，请提供可读取的公开资料')
        pages = [clean_text(page.extract_text() or '') for page in reader.pages]
        # Do not silently index an incomplete document with unreadable/scanned pages.
        if not pages or any(len(re.sub(r'\s', '', page)) < 10 for page in pages):
            raise ValueError('PDF 含空白或扫描页，需要先完成 OCR 并核对原文')
        if len(pages) >= 3:
            edges = Counter(line for page in pages for line in set(
                page.splitlines()[:2] + page.splitlines()[-2:]) if 0 < len(line) < 70)
            repeated = {line for line, count in edges.items() if count >= max(3, len(pages) * .6)}
            pages = ['\n'.join(line for i, line in enumerate(page.splitlines())
                     if not (line in repeated and (i < 2 or i >= len(page.splitlines()) - 2)))
                     for page in pages]
        return [(f'第{i}页', text) for i, text in enumerate(pages, 1)]
    if path.suffix.lower() in {'.txt', '.md', '.html', '.htm'}:
        text = path.read_text('utf-8-sig')
        if path.suffix.lower() in {'.html', '.htm'}:
            parser = _DocumentHTML()
            parser.feed(text)
            text = ''.join(parser.parts)
        text = clean_text(text)
        if not text:
            raise ValueError('文档没有可索引文字')
        return [(path.name, text)]
    raise ValueError('支持文本 PDF、UTF-8 TXT、Markdown 和保存的 HTML')


def import_chunks(path, scope):
    """Only a file matching the reviewed source hash may enter its product scope."""
    path = Path(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != scope.sha256:
        raise ValueError('文件与该份额已核验来源的 SHA256 不一致，不能归入此版本')
    chunks = []
    for locator, text in read_pages(path):
        for part, chunk in enumerate(split_text(text), 1):
            chunks.append({'locator': f'{locator} · 段{part}', 'text': chunk, 'quote': '',
                           'kind': 'source'})
    if not chunks:
        raise ValueError('文档没有可索引段落')
    return chunks


def reviewed_chunks(contract):
    return [{**passage, 'kind': 'reviewed', 'topic': topic}
            for topic, passage in contract['passages'].items()]
