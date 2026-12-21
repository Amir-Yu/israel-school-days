"""Turns parsed Shahaf weeks into calendar events for the lessons a child attends. No HA imports."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, tzinfo
from typing import Literal

from .logic import WEEKEND, DayStatus
from .shahaf_parser import Week

_GROUP_LINE = "לקבוצה של "
_CANCEL_SHAPE = re.compile(r"^ביטול .+, .+$")
_FILL_SHAPE = re.compile(r"^.+ <- .+$")
_EXTRA_PREFIX = "תגבור "
_LESSON_KINDS = {"lesson", "cancelled", "maybe_cancelled", "notice"}


@dataclass(frozen=True)
class SchoolEvent:
    start: datetime
    end: datetime
    title: str
    kind: Literal["lesson", "cancelled", "maybe_cancelled", "exam", "extra", "notice"]
    location: str = ""
    description: str = ""


def groups_in(week: Week) -> list[str]:
    return sorted({lesson.key for cell in week.cells.values() for lesson in cell.lessons})


def group_label(key: str) -> str:
    subject, _, teacher = key.rpartition("|")
    return f"{subject} — {teacher}"


_DAY_LETTERS = {6: "א׳", 0: "ב׳", 1: "ג׳", 2: "ד׳", 3: "ה׳", 4: "ו׳", 5: "ש׳"}  # by date.weekday()


def group_labels(week: Week) -> dict[str, str]:
    """key -> "subject — teacher · rooms · days and periods", so parallel groups can be told apart."""
    rooms: dict[str, list[str]] = {}
    slots: dict[str, list[tuple[date, int]]] = {}
    for (day, number), cell in sorted(week.cells.items()):
        for lesson in cell.lessons:
            if lesson.room and lesson.room not in rooms.setdefault(lesson.key, []):
                rooms[lesson.key].append(lesson.room)
            slots.setdefault(lesson.key, []).append((day, number))
    return {key: _label(key, rooms.get(key, []), found) for key, found in sorted(slots.items())}


def _label(key: str, rooms: list[str], slots: list[tuple[date, int]]) -> str:
    runs: list[list] = []  # [day, first period, last period]
    for day, number in slots:
        if runs and runs[-1][0] == day and runs[-1][2] + 1 >= number:
            runs[-1][2] = max(runs[-1][2], number)
        else:
            runs.append([day, number, number])
    when = ", ".join(
        f"{_DAY_LETTERS[day.weekday()]} {first}" + (f"-{last}" if last != first else "")
        for day, first, last in runs
    )
    return " · ".join(part for part in (group_label(key), ", ".join(rooms), when) if part)


def _teacher(key: str) -> str:
    return key.rsplit("|", 1)[-1]


def _exam(text: str, teachers: set[str]) -> tuple[str, str, str] | None:
    """(title, room, teacher line) when the exam is for one of our teachers (or for everyone)."""
    lines = text.split("\n")
    group = next(
        (line[len(_GROUP_LINE) :] for line in lines[1:] if line.startswith(_GROUP_LINE)), None
    )
    if group is not None and not any(name in group for name in teachers):
        return None
    head = lines[0]
    title, sep, room = head.rpartition(", ")
    if not sep:
        title, room = head, ""
    return title, room, group or ""


def build_events(regular: Week, changed: Week, picked: set[str], tz: tzinfo) -> list[SchoolEvent]:
    teachers = {_teacher(key) for key in picked}
    periods = {**changed.periods, **regular.periods}
    exams: list[tuple[int, SchoolEvent]] = []
    events: list[SchoolEvent] = []

    for day, number in sorted(set(regular.cells) | set(changed.cells)):
        period = periods.get(number)
        if period is None:
            continue
        reg = regular.cells.get((day, number))
        new = changed.cells.get((day, number))
        changes = new.changes if new else ()
        shown = set(new.lessons) if new else set()
        start = datetime.combine(day, period.start, tzinfo=tz)
        end = datetime.combine(day, period.end, tzinfo=tz)

        def make(title, kind, location="", description="", start=start, end=end):
            return SchoolEvent(start, end, title, kind, location, description)

        used: set[int] = set()
        exam_here = False
        for i, change in enumerate(changes):
            if change.kind == "exam":
                used.add(i)
                if found := _exam(change.text, teachers):
                    title, room, teacher = found
                    exams.append((number, make(title, "exam", room, teacher)))
                    exam_here = True

        mine = [x for x in (reg.lessons if reg else ()) if x.key in picked]
        for lesson in () if exam_here else mine:
            cancel = f"ביטול {lesson.subject}, {lesson.teacher}"
            subs = [
                (i, c.text.split(" <- ", 1)[1])
                for i, c in enumerate(changes)
                if c.kind == "fill" and c.text.startswith(f"{lesson.teacher} <- ")
            ]
            cancelled = [
                i for i, c in enumerate(changes) if c.kind == "cancel" and c.text == cancel
            ]
            if cancelled:
                used.update(cancelled)
                events.append(
                    make(f"בוטל: {lesson.subject}", "cancelled", lesson.room, lesson.teacher)
                )
            elif subs:
                used.update(i for i, _ in subs)
                note = "\n".join(f"מילוי מקום: {rest}" for _, rest in subs)
                events.append(
                    make(lesson.subject, "lesson", lesson.room, f"{lesson.teacher}\n{note}")
                )
            elif lesson in shown:
                events.append(make(lesson.subject, "lesson", lesson.room, lesson.teacher))
            else:
                events.append(
                    make(
                        f"ייתכן שבוטל: {lesson.subject}",
                        "maybe_cancelled",
                        lesson.room,
                        lesson.teacher,
                    )
                )

        for i, change in enumerate(changes):
            if i in used:
                continue
            text = change.text
            if change.kind == "fill" and text.startswith(_EXTRA_PREFIX):
                who, _, rest = text[len(_EXTRA_PREFIX) :].partition(", ")
                if who in teachers:
                    events.append(make(f"תגבור: {rest}", "extra", description=who))
                continue
            known = (change.kind == "cancel" and _CANCEL_SHAPE.match(text)) or (
                change.kind == "fill" and _FILL_SHAPE.match(text)
            )
            if known:
                continue  # about someone else's group
            if change.kind == "event" or any(name in text for name in teachers):
                events.append(make(text.replace("\n", " "), "notice"))

    events += _merge_exams(exams)
    return sorted(events, key=lambda e: e.start)


def _merge_exams(exams: list[tuple[int, SchoolEvent]]) -> list[SchoolEvent]:
    merged: list[tuple[int, SchoolEvent]] = []
    for number, event in sorted(exams, key=lambda x: (x[1].start.date(), x[1].title, x[0])):
        if merged:
            last_number, last = merged[-1]
            if (
                last.start.date() == event.start.date()
                and last.title == event.title
                and number == last_number + 1
            ):
                merged[-1] = (number, replace(last, end=event.end))
                continue
        merged.append((number, event))
    return [event for _, event in merged]


def apply_ministry(
    events: list[SchoolEvent], status_for: Callable[[date], DayStatus]
) -> list[SchoolEvent]:
    """Hide regular lessons on closure days and after a short day's end. Exams and extras stay."""
    kept = []
    for event in events:
        if event.kind in _LESSON_KINDS:
            status = status_for(event.start.date())
            if status.state == "no_school" and status.reason != WEEKEND:
                continue
            if (
                status.state == "short_day"
                and status.ends_at is not None
                and event.start.time() >= status.ends_at
            ):
                continue
        kept.append(event)
    return kept
