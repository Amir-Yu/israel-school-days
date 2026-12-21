from datetime import date, time

import pytest

from custom_components.israel_school_days.shahaf_parser import (
    Change,
    GroupLesson,
    ShahafPageError,
    parse_week,
)

from .shahaf_pages import change, lesson, page

TODAY = date(2026, 12, 21)


def test_parses_lessons_periods_and_dates():
    rows = {1: {1: lesson("מתמטיקה 5", "כהן דנה", 'ח-י"א6') + lesson("ספורט", "לוי רון", "")}}
    week = parse_week(page(rows=rows), "7", TODAY)
    assert week.dates[0] == date(2026, 12, 20) and len(week.dates) == 6
    assert (week.periods[1].start, week.periods[1].end) == (time(9, 0), time(9, 45))
    assert week.cells[(date(2026, 12, 21), 1)].lessons == (
        GroupLesson("מתמטיקה 5", 'ח-י"א6', "כהן דנה"),
        GroupLesson("ספורט", "", "לוי רון"),
    )


def test_room_with_parentheses():
    week = parse_week(page(rows={0: {0: lesson("כימיה", "א ב", "מעבדה (ב)")}}), "7", TODAY)
    assert week.cells[(date(2026, 12, 20), 0)].lessons[0].room == "מעבדה (ב)"


@pytest.mark.parametrize(
    ("css", "kind"),
    [
        ("TableFreeChange", "cancel"),
        ("TableFillChange", "fill"),
        ("TableExamChange", "exam"),
        ("TableEventChange", "event"),
        ("TableNewThing", "other"),
    ],
)
def test_change_kinds(css, kind):
    week = parse_week(page(rows={0: {0: change(css, "שורה א\nשורה ב")}}), "7", TODAY)
    assert week.cells[(date(2026, 12, 20), 0)].changes == (Change(kind, "שורה א\nשורה ב"),)


def test_year_rollover():
    html = page(dates=("27.12", "28.12", "29.12", "30.12", "31.12", "01.01"))
    week = parse_week(html, "7", date(2026, 12, 27))
    assert week.dates[-2:] == (date(2026, 12, 31), date(2027, 1, 1))


def test_other_class_is_rejected():
    with pytest.raises(ShahafPageError) as err:
        parse_week(page(cls="18"), "99999", TODAY)
    assert err.value.reason == "wrong_class"


def test_page_without_table_is_rejected():
    with pytest.raises(ShahafPageError) as err:
        parse_week("<html>Unknown school site.</html>", "7", TODAY)
    assert err.value.reason == "no_table"


def test_week_without_lessons_is_valid():
    assert parse_week(page(rows={}), "7", TODAY).cells == {}
