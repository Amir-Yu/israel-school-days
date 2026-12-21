from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from custom_components.israel_school_days.logic import WEEKEND, DayStatus
from custom_components.israel_school_days.shahaf_logic import (
    apply_ministry,
    build_events,
    group_labels,
    groups_in,
)
from custom_components.israel_school_days.shahaf_parser import parse_week

from .shahaf_pages import change, lesson, page

TZ = ZoneInfo("Asia/Jerusalem")
MATH = lesson("מתמטיקה", "כהן דנה")
OTHER = lesson("מתמטיקה 3", "לוי רון")
HIST = lesson("היסטוריה", "בר טל")
PICKED = {"מתמטיקה|כהן דנה", "היסטוריה|בר טל"}


def _events(regular, changed):
    def week(rows):
        return parse_week(page(rows=rows), "7", date(2026, 12, 21))

    return build_events(week(regular), week(changed), PICKED, TZ)


def _brief(events):
    return [(e.kind, e.title) for e in events]


def test_only_picked_groups():
    events = _events({1: {0: MATH + OTHER}}, {1: {0: MATH + OTHER}})
    assert _brief(events) == [("lesson", "מתמטיקה")]
    assert events[0].start == datetime(2026, 12, 20, 9, 0, tzinfo=TZ)


def test_cancelled_and_substitute():
    regular = {1: {0: MATH}, 2: {0: HIST}}
    changed = {
        1: {0: change("TableFreeChange", "ביטול מתמטיקה, כהן דנה")},
        2: {0: change("TableFillChange", "בר טל <- גל נוי ח-2")},
    }
    first, second = _events(regular, changed)
    assert (first.kind, first.title) == ("cancelled", "בוטל: מתמטיקה")
    assert second.kind == "lesson" and "מילוי מקום: גל נוי ח-2" in second.description


def test_other_groups_changes_are_ignored():
    changed = {1: {0: MATH + change("TableFreeChange", "ביטול מתמטיקה 3, לוי רון")}}
    assert _brief(_events({1: {0: MATH + OTHER}}, changed)) == [("lesson", "מתמטיקה")]


def test_exam_replaces_lessons_and_merges_periods():
    exam = change("TableExamChange", "מבחן היסטוריה, ח-6\nלקבוצה של בר טל")
    events = _events({1: {0: MATH}, 2: {0: MATH}}, {1: {0: exam}, 2: {0: exam}})
    assert _brief(events) == [("exam", "מבחן היסטוריה")]
    assert (events[0].start.hour, events[0].end.hour, events[0].location) == (9, 10, "ח-6")


def test_lesson_hidden_by_another_groups_exam_is_only_maybe_cancelled():
    exam = change("TableExamChange", "מבחן\nלקבוצה של לוי רון")
    assert _brief(_events({1: {0: MATH}}, {1: {0: exam}})) == [
        ("maybe_cancelled", "ייתכן שבוטל: מתמטיקה")
    ]


def test_extra_lesson_of_picked_teacher():
    changed = {
        1: {
            0: change("TableFillChange", "תגבור כהן דנה, מתמטיקה ח-3")
            + change("TableFillChange", "תגבור לוי רון, מתמטיקה 3 ח-4")
        }
    }
    assert _brief(_events({1: {}}, changed)) == [("extra", "תגבור: מתמטיקה ח-3")]


def test_unknown_change_about_my_teacher_is_shown():
    changed = {1: {0: MATH + change("TableNewThing", "שינוי חדר כהן דנה")}}
    assert ("notice", "שינוי חדר כהן דנה") in _brief(_events({1: {0: MATH}}, changed))


def test_groups_in():
    week = parse_week(page(rows={1: {0: MATH + OTHER, 1: MATH}}), "7", date(2026, 12, 21))
    assert groups_in(week) == ["מתמטיקה 3|לוי רון", "מתמטיקה|כהן דנה"]


def test_ministry_calendar_filters_regular_lessons_only():
    changed = {1: {0: MATH + change("TableFillChange", "תגבור כהן דנה, מתמטיקה ח-3"), 5: MATH}}
    events = _events({1: {0: MATH, 5: MATH}}, changed)

    def status_for(day):
        if day.weekday() == 4:
            return DayStatus("no_school", WEEKEND, None, None)  # the site decides on Fridays
        return DayStatus("no_school", "חנוכה", None, "official")

    assert [(e.kind, e.start.day) for e in apply_ministry(events, status_for)] == [
        ("extra", 20),
        ("lesson", 25),
    ]


def test_short_day_cuts_lessons():
    rows = {1: {0: MATH}, 5: {0: MATH}}
    events = _events(rows, rows)
    short = DayStatus("short_day", "צום", time(13, 0), "official")
    kept = apply_ministry(events, lambda day: short)
    assert [e.start.hour for e in kept] == [9]


def test_group_labels_tell_parallel_groups_apart():
    rows = {1: {0: MATH + OTHER, 1: MATH}, 2: {0: MATH}}
    week = parse_week(page(rows=rows), "7", date(2026, 12, 21))
    assert group_labels(week) == {
        "מתמטיקה 3|לוי רון": "מתמטיקה 3 — לוי רון · ח-1 · א׳ 1",
        "מתמטיקה|כהן דנה": "מתמטיקה — כהן דנה · ח-1 · א׳ 1-2, ב׳ 1",
    }


def test_group_labels_list_each_room_once_and_skip_missing_rooms():
    mixed = lesson("כימיה", "גל נוי", "מעבדה") + lesson("ספורט", "בר טל", "")
    rows = {1: {0: mixed}, 3: {2: lesson("כימיה", "גל נוי", "ח-2")}}
    labels = group_labels(parse_week(page(rows=rows), "7", date(2026, 12, 21)))
    assert labels["כימיה|גל נוי"] == "כימיה — גל נוי · מעבדה, ח-2 · א׳ 1, ג׳ 3"
    assert labels["ספורט|בר טל"] == "ספורט — בר טל · א׳ 1"
