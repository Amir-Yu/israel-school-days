"""Reads a Shahaf class page (public school website) into lessons and changes. No HA imports."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, time
from html.parser import HTMLParser
from typing import Literal

_DATE = re.compile(r"(\d{1,2})\.(\d{2})")
_TIME = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")
_NUMBER = re.compile(r"^\s*(\d+)\s*$")

_KINDS = {
    "TableFreeChange": "cancel",
    "TableFillChange": "fill",
    "TableExamChange": "exam",
    "TableEventChange": "event",
}


class ShahafPageError(Exception):
    """The page is not a usable class page. `reason`: no_table | wrong_class | bad_markup."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class GroupLesson:
    subject: str
    room: str
    teacher: str

    @property
    def key(self) -> str:
        return f"{self.subject}|{self.teacher}"


@dataclass(frozen=True)
class Change:
    kind: Literal["cancel", "fill", "exam", "event", "other"]
    text: str


@dataclass(frozen=True)
class Cell:
    lessons: tuple[GroupLesson, ...]
    changes: tuple[Change, ...]


@dataclass(frozen=True)
class Period:
    number: int
    start: time
    end: time


@dataclass(frozen=True)
class Week:
    class_id: str
    dates: tuple[date, ...]
    periods: dict[int, Period]
    cells: dict[tuple[date, int], Cell]


def _clean(text: str) -> str:
    """nbsp and runs of blanks collapse to one space; each line is stripped."""
    lines = (re.sub(r"[ \t\r\n\xa0]+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(lines)


def _classes(attrs: dict) -> set[str]:
    return set((attrs.get("class") or "").split())


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.has_table = False
        self.selected_class: str | None = None
        self.header: dict[int, str] = {}  # data-day -> header text without the holiday span
        self.rows: list[dict] = []  # one per period row
        self._row: dict | None = None
        self._cell: str | None = None  # "title" | "name" | "cell"
        self._day = -1
        self._text: list[str] = []
        self._holiday = False
        self._hour = False
        self._times: list[str] = []
        self._item: dict | None = None  # the lesson/change div being read
        self._in_b = False
        self._select_cls = False
        self._option: str | None = None
        self._option_selected = False

    # -- tags
    def handle_starttag(self, tag, attrs_list):
        attrs = dict(attrs_list)
        classes = _classes(attrs)
        if tag == "select":
            self._select_cls = attrs.get("name") == "cls"
        elif tag == "option" and self._select_cls:
            self._option = attrs.get("value")
            self._option_selected = "selected" in attrs
            if self._option_selected:
                self.selected_class = self._option
        elif tag == "table" and "TTTable" in classes:
            self.has_table = True
        elif not self.has_table:
            return
        elif tag == "tr":
            self._row = {"title": [], "name": None, "cells": []}
        elif tag == "td" and self._row is not None:
            self._start_td(attrs, classes)
        elif tag == "span" and self._cell:
            self._holiday = "Holiday" in classes
            self._hour = "hour-time" in classes
        elif tag == "div" and self._cell == "cell":
            if "TTLesson" in classes:
                self._item = {"type": "lesson", "subject": [], "room": [], "teacher": [], "at": 0}
            elif "TTChange" in classes:
                kind = next((_KINDS[c] for c in classes if c in _KINDS), "other")
                self._item = {"type": "change", "kind": kind, "text": []}
        elif tag == "b" and self._item and self._item["type"] == "lesson":
            self._in_b = True
        elif tag == "br":
            if self._item and self._item["type"] == "lesson":
                self._item["at"] = 2  # after the first <br/>: the teacher
            elif self._item:
                self._item["text"].append("\n")
            elif self._cell == "name":
                self._text.append("\n")

    def _start_td(self, attrs, classes):
        day = attrs.get("data-day", "")
        self._day = int(day) if day.isdigit() else -1
        self._text, self._times = [], []
        if "CTitle" in classes:
            self._cell = "title"
        elif "CName" in classes:
            self._cell = "name"
        elif "TTCell" in classes:
            self._cell = "cell"
            self._row["cells"].append({"day": self._day, "lessons": [], "changes": []})
        else:
            self._cell = None

    def handle_endtag(self, tag):
        if tag == "select":
            self._select_cls = False
        elif tag == "b":
            self._in_b = False
            if self._item and self._item["type"] == "lesson":
                self._item["at"] = 1  # between </b> and <br/>: the room
        elif tag == "span":
            self._holiday = self._hour = False
        elif tag == "div" and self._item:
            self._finish_item()
        elif tag == "td" and self._cell:
            self._finish_td()
        elif tag == "tr" and self._row is not None:
            if self._row["cells"]:
                self.rows.append(self._row)
            self._row = None

    def _finish_item(self):
        item, self._item = self._item, None
        cell = self._row["cells"][-1]
        if item["type"] == "change":
            cell["changes"].append((item["kind"], _clean("".join(item["text"]))))
            return
        room = _clean("".join(item["room"]))
        if "(" in room and ")" in room:
            room = room[room.index("(") + 1 : room.rindex(")")].strip()
        else:
            room = ""
        cell["lessons"].append(
            (_clean("".join(item["subject"])), room, _clean("".join(item["teacher"])))
        )

    def _finish_td(self):
        text = _clean("".join(self._text))
        if self._cell == "title":
            self.header[self._day] = text
        elif self._cell == "name":
            self._row["name"] = (text, self._times)
        self._cell = None

    def handle_data(self, data):
        if self._item:
            if self._item["type"] == "change":
                self._item["text"].append(data)
            elif self._in_b:
                self._item["subject"].append(data)
            else:
                self._item[("subject", "room", "teacher")[self._item["at"]]].append(data)
        elif self._cell == "title" and not self._holiday:
            self._text.append(data)
        elif self._cell == "name":
            if self._hour:
                self._times.append(data.strip())
            else:
                self._text.append(data)


def _header_date(text: str, today: date) -> date:
    match = _DATE.search(text)
    if not match:
        raise ShahafPageError("bad_markup")
    day, month = int(match.group(1)), int(match.group(2))
    candidates = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            continue
    if not candidates:
        raise ShahafPageError("bad_markup")
    return min(candidates, key=lambda c: abs((c - today).days))


def _clock(text: str) -> time:
    match = _TIME.match(text)
    if not match:
        raise ShahafPageError("bad_markup")
    try:
        return time(int(match.group(1)), int(match.group(2)))
    except ValueError:
        raise ShahafPageError("bad_markup") from None


def parse_week(page: str, class_id: str, today: date) -> Week:
    parser = _Page()
    parser.feed(page)
    parser.close()
    if not parser.has_table:
        raise ShahafPageError("no_table")
    if parser.selected_class != class_id:
        raise ShahafPageError("wrong_class")
    if not parser.header:
        raise ShahafPageError("bad_markup")

    by_day = {day: _header_date(text, today) for day, text in sorted(parser.header.items())}
    periods: dict[int, Period] = {}
    cells: dict[tuple[date, int], Cell] = {}
    for row in parser.rows:
        if row["name"] is None:
            raise ShahafPageError("bad_markup")
        text, times = row["name"]
        number = _NUMBER.match(text.split("\n")[0])
        if not number or len(times) != 2:
            raise ShahafPageError("bad_markup")
        n = int(number.group(1))
        periods[n] = Period(n, _clock(times[0]), _clock(times[1]))
        for cell in row["cells"]:
            day = by_day.get(cell["day"])
            if day is None or not (cell["lessons"] or cell["changes"]):
                continue
            cells[(day, n)] = Cell(
                tuple(
                    GroupLesson(subject, room, teacher)
                    for subject, room, teacher in cell["lessons"]
                ),
                tuple(Change(kind, text) for kind, text in cell["changes"]),
            )
    return Week(class_id, tuple(by_day.values()), periods, cells)
