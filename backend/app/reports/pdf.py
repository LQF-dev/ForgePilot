"""Paginated, searchable PDF with an embedded subset of a local Chinese TrueType font."""

import os
import re
from io import BytesIO
from pathlib import Path
from threading import Lock

from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.pdfbase import pdfmetrics  # type: ignore[import-untyped]
from reportlab.pdfbase.ttfonts import TTFont  # type: ignore[import-untyped]
from reportlab.pdfgen.canvas import Canvas  # type: ignore[import-untyped]

from .document import Document, Row, Table, is_rate

FONT = "ForgePilotChinese"
LOCK = Lock()
WIDTH, HEIGHT = A4
LEFT = 32
SPAN = WIDTH - LEFT * 2
NAVY = "#12314B"
TEAL = "#087C78"


class FontUnavailable(Exception):
    pass


def register_font() -> None:
    if FONT in pdfmetrics.getRegisteredFontNames():
        return
    options = [
        Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts/simhei.ttf",
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    ]
    custom = os.getenv("FORGEPILOT_PDF_FONT")
    for path in [Path(custom)] if custom else options:
        if path.is_file():
            try:
                pdfmetrics.registerFont(TTFont(FONT, str(path)))
                return
            except Exception as exc:
                raise FontUnavailable("无法加载中文字体，请检查 FORGEPILOT_PDF_FONT") from exc
    raise FontUnavailable("请安装中文 TrueType 字体或配置 FORGEPILOT_PDF_FONT")


def wrap(text: str, width: float, size: float) -> list[str]:
    lines = []
    line = ""
    used = 0.0
    for token in re.findall(r"[A-Za-z0-9_.%+-]+|.", text):
        token_width = pdfmetrics.stringWidth(token, FONT, size)
        pieces = [token] if token_width <= width else list(token)
        for c in pieces:
            w = pdfmetrics.stringWidth(c, FONT, size)
            if used + w > width and line:
                lines.append(line.rstrip())
                line = ""
                used = 0
            if not line and c.isspace():
                continue
            line += c
            used += w
    return lines + [line]


def display(t: Table, row: Row, i: int) -> str:
    value = row[i]
    if value is None:
        return "不适用"
    if isinstance(value, (float, int)):
        return (f"{value:g}" if isinstance(value, float) else str(value)) + (
            "%" if is_rate(t, row, i) else ""
        )
    return str(value)


class Pages:
    def __init__(self, doc: Document, out: BytesIO):
        self.doc = doc
        self.c = Canvas(out, pagesize=A4)
        self.c.setTitle(doc.title)
        self.c.setAuthor("ForgePilot")
        self.page = 0
        self.new_page()

    def text(self, x: float, y: float, text: str, size: float, color: str = NAVY) -> None:
        self.c.setFillColor(color)
        self.c.setFont(FONT, size)
        self.c.drawString(x, y, text)

    def new_page(self) -> None:
        if self.page:
            self.c.showPage()
        self.page += 1
        self.c.setFillColor(NAVY)
        self.c.rect(0, HEIGHT - 84, WIDTH, 84, fill=1, stroke=0)
        self.text(LEFT, HEIGHT - 23, "FORGEPILOT    /    生产计划", 10, "#7CE2D4")
        size = min(15, 15 * SPAN / pdfmetrics.stringWidth(self.doc.title, FONT, 15))
        self.text(LEFT, HEIGHT - 47, self.doc.title, size, "#FFFFFF")
        self.text(LEFT, HEIGHT - 68, self.doc.subtitle, 9, "#DAE8F2")
        self.text(LEFT, 21, "ForgePilot    /    差值按目标减基准计算    /    数量单位为件", 8, TEAL)
        self.text(WIDTH - 80, 21, f"第 {self.page} 页", 9)
        self.y = HEIGHT - 98

    def band(self, lines: list[list[str]], h: int, bg: str, color: str) -> None:
        self.c.setFillColor(bg)
        self.c.rect(LEFT, self.y - h, SPAN, h, fill=1, stroke=0)
        x = LEFT
        for col, w in zip(lines, self.widths, strict=True):
            for j, s in enumerate(col):
                self.text(x + 4, self.y - 13 - j * 12, s, 8.5, color)
            x += w
        self.y -= h

    def heading(self, t: Table, continued: bool = False) -> None:
        self.text(LEFT, self.y - 14, t.title + ("（续）" if continued else ""), 12, TEAL)
        self.y -= 23
        lines = [wrap(s, w - 8, 8.5) for s, w in zip(t.headers, self.widths, strict=True)]
        self.band(lines, 8 + 12 * max(map(len, lines)), TEAL, "#FFFFFF")

    def table(self, t: Table) -> None:
        self.widths = [SPAN * w / sum(t.widths) for w in t.widths]
        if self.y < 145 or (t.title == "版本来源" and self.y < 100 + len(t.rows) * 20):
            self.new_page()
        self.c.bookmarkPage(t.title)
        self.c.addOutlineEntry(t.title, t.title)
        self.heading(t)
        for n, row in enumerate(t.rows):
            lines = [wrap(display(t, row, i), w - 8, 8.5) for i, w in enumerate(self.widths)]
            height = max(map(len, lines))
            offset = 0
            while offset < height:
                space = int((self.y - 48) // 12)
                if space < 1 or (not offset and height > space and height <= 52 and self.y < 680):
                    self.new_page()
                    self.heading(t, True)
                    continue
                count = min(space, height - offset)
                self.band(
                    [col[offset : offset + count] for col in lines],
                    8 + 12 * count,
                    "#EDF4F8" if n % 2 == 0 else "#FAFCFD",
                    NAVY,
                )
                offset += count
        self.y -= 12


def pdf(doc: Document) -> bytes:
    # ReportLab shares registered TTFont state between documents in this process.
    with LOCK:
        register_font()
        buf = BytesIO()
        pages = Pages(doc, buf)
        for t in doc.tables:
            pages.table(t)
        pages.c.save()
        return buf.getvalue()
