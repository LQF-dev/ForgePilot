"""Write native numbers and dates. Never interpret business values as formulas or links."""

from datetime import date
from io import BytesIO
from math import ceil
from unicodedata import east_asian_width

from xlsxwriter import Workbook  # type: ignore[import-untyped]

from .document import Document, is_rate


def excel(doc: Document) -> bytes:
    buf = BytesIO()
    with Workbook(
        buf, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    ) as book:
        book.set_properties({"title": doc.title, "author": "ForgePilot"})
        base = {"font_name": "Microsoft YaHei", "font_size": 10, "valign": "vcenter"}
        title = book.add_format(
            {
                **base,
                "bg_color": "#12314B",
                "font_color": "white",
                "font_size": 14,
                "bold": True,
                "indent": 1,
            }
        )
        sub = book.add_format({**base, "bg_color": "#E4F4F1", "font_color": "#115E59", "indent": 1})
        header = book.add_format(
            {**base, "bg_color": "#087C78", "font_color": "white", "align": "center", "bold": True}
        )
        styles = {
            (i, k): book.add_format(
                {
                    **base,
                    "font_color": "#16354C",
                    "bg_color": bg,
                    "text_wrap": True,
                    "align": "left" if k == "text" else "center",
                    "num_format": fmt,
                }
            )
            for i, bg in enumerate(("#F1F6FA", "#FFFFFF"))
            for k, fmt in (
                ("text", "General"),
                ("date", "yyyy-mm-dd"),
                ("number", "General"),
                ("rate", "0.00%"),
            )
        }
        for t in doc.tables:
            ws = book.add_worksheet(t.title)
            ws.hide_gridlines(2)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(0, 2)
            ws.set_tab_color("#087C78" if "差异" not in t.title else "#C57026")
            last = len(t.headers) - 1
            widths = [max(w + 4, ceil(w * 125 / sum(t.widths))) for w in t.widths]
            for i, w in enumerate(widths):
                ws.set_column(i, i, w)
            ws.merge_range(0, 0, 0, last, doc.title, title)
            ws.merge_range(1, 0, 1, last, t.title + "    /    " + doc.subtitle, sub)
            ws.set_row(0, 34)
            ws.set_row(1, 24)
            ws.set_row(2, 25)
            ws.write_row(2, 0, t.headers, header)
            ws.freeze_panes(3, 1)
            if t.rows:
                ws.autofilter(2, 0, len(t.rows) + 2, last)
            for n, row in enumerate(t.rows, 3):
                lines = 1
                for i, cell in enumerate(row):
                    value = cell if cell is not None else "不适用"
                    if isinstance(value, str):
                        kind = "text"
                        count = sum(2 if east_asian_width(c) in "WF" else 1 for c in value)
                        lines = max(lines, ceil(count / (widths[i] - 3)))
                    elif isinstance(value, date):
                        kind = "date"
                    elif is_rate(t, row, i):
                        kind = "rate"
                        value = value / 100
                    else:
                        kind = "number"
                    if ws.write(n, i, value, styles[n % 2, kind]) != 0:
                        raise ValueError("数据超过 Excel 单元格或工作表限制")
                ws.set_row(n, min(409, 8 + 17 * lines))
    return buf.getvalue()
