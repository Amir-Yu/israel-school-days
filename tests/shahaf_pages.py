"""Builds pages shaped like a Shahaf class page. All names are invented."""

from html import escape


def lesson(subject, teacher, room="ח-1"):
    where = f"&nbsp;&nbsp;({escape(room)})" if room else ""
    return f'<div class="TTLesson"><b>{escape(subject)}</b>{where}<br/>{escape(teacher)}</div>'


def change(
    css, text
):  # css: TableFreeChange / TableFillChange / TableExamChange / TableEventChange
    body = "<br/>".join(escape(part) for part in text.split("\n"))
    return f'<div class="TTChange {css}">{body}</div>'


def page(cls="7", dates=("20.12", "21.12", "22.12", "23.12", "24.12", "25.12"), rows=None):
    """rows: {period number: {data-day: html}}; period n starts at (8 + n):00 and lasts 45 min."""
    heads = "".join(
        f'<td class="CTitle" data-day="{d}"><span>יום {d} {x}</span> '
        f'<span class="Holiday">חג 1.1</span></td>'
        for d, x in enumerate(dates)
    )
    body = ""
    for n, cells in sorted((rows or {}).items()):
        tds = "".join(
            f'<td class="TTCell" data-day="{d}">\n  {cells.get(d, "")}\n</td>'
            for d in range(len(dates))
        )
        body += (
            f'<tr><td class="CName"><b>{n}<br/><span class="hour-time">{8 + n:02}:00</span><br/>'
            f'<span class="hour-time">{8 + n:02}:45</span></b></td>{tds}</tr>'
        )
    options = "".join(
        f'<option value="{v}"{' selected="selected"' if v == cls else ""}>כיתה {v}</option>'
        for v in ("18", "7")
    )
    return (
        f'<html><body><select id="tt-cls-1" name="cls">{options}</select>'
        f'<table class="TTTable" dir="rtl"><tr><td class="CName"></td>{heads}</tr>{body}</table>'
        "</body></html>"
    )
