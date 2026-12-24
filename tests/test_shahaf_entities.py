import aiohttp
import pytest
from homeassistant.core import SupportsResponse
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity_component import async_update_entity
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.israel_school_days.const import DATASET_URLS, DOMAIN

from .shahaf_pages import change, lesson, page

BASE = "https://school.shahaf.site"
MATH, OTHER, HIST = (
    lesson("מתמטיקה", "כהן דנה"),
    lesson("מתמטיקה 3", "לוי רון"),
    lesson("היסטוריה", "בר טל"),
)
DATA = {
    "child_name": "Noa",
    "track": "state",
    "level": "elementary",
    "days_per_week": "5",
    "observes_fasts": False,
    "school_url": f"{BASE}/?cls=7",
    "groups": ["מתמטיקה|כהן דנה", "היסטוריה|בר טל"],
}
NEXT = ("27.12", "28.12", "29.12", "30.12", "31.12", "01.01")
REGULAR = {1: {0: MATH + OTHER, 1: MATH}, 2: {1: HIST}}
CHANGED = {
    1: {0: MATH + OTHER, 1: change("TableFreeChange", "ביטול מתמטיקה, כהן דנה")},
    2: {1: HIST},
}


def _mock_site(aioclient_mock, regular=REGULAR, changed=CHANGED, exc=None):
    aioclient_mock.clear_requests()
    for url in DATASET_URLS:
        aioclient_mock.get(url, exc=aiohttp.ClientError())
    for tab, rows in (("timetable", regular), ("changestable", changed)):
        for week, dates in ((0, None), (1, NEXT)):
            url = f"{BASE}/?cls=7&tab={tab}&week={week}"
            if exc:
                aioclient_mock.get(url, exc=exc)
            else:
                html = page(rows=rows) if dates is None else page(dates=dates, rows={})
                aioclient_mock.get(url, text=html)


@pytest.fixture
async def setup(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Asia/Jerusalem")
    freezer.move_to("2026-12-20T20:00:00+02:00")  # Sunday evening; tomorrow is Monday 21.12

    async def _go(data=None, **site):
        _mock_site(aioclient_mock, **site)
        entry = MockConfigEntry(domain=DOMAIN, data=data or DATA, unique_id="noa", title="Noa")
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _go


async def _refresh(hass):
    (coordinator,) = hass.data[DOMAIN]["shahaf"].values()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return coordinator


def _issue(hass, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"groups_missing_{entry.entry_id}")


async def _events(hass, entity="calendar.noa_school_lessons"):
    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "start_date_time": "2026-12-20T00:00:00+02:00",
            "end_date_time": "2026-12-27T00:00:00+02:00",
        },
        target={"entity_id": entity},
        blocking=True,
        return_response=True,
    )
    return response[entity]["events"]


async def test_calendar_shows_only_picked_groups(hass, setup):
    await setup()
    titles = [e["summary"] for e in await _events(hass)]
    assert titles == ["מתמטיקה", "בוטל: מתמטיקה", "היסטוריה"]


async def test_tomorrow_schedule_from_site(hass, setup):
    await setup()
    state = hass.states.get("sensor.noa_tomorrow_schedule")
    assert state.state == "1"
    assert [x["title"] for x in state.attributes["lessons"]] == ["היסטוריה"]
    assert state.attributes["notes"] == ["בוטל: מתמטיקה"]
    assert state.attributes["first_start"] == "10:00"


async def test_manual_calendar_adds_only_all_day_notes(hass, setup):
    await setup(data={**DATA, "timetable_calendar": "calendar.noa_timetable"})

    async def get_events(call):
        events = [
            {"start": "2026-12-21", "end": "2026-12-21", "summary": "להביא בגדי ספורט"},
            {
                "start": "2026-12-21T08:00:00+02:00",
                "end": "2026-12-21T08:45:00+02:00",
                "summary": "אנגלית",
            },
        ]
        return {"calendar.noa_timetable": {"events": events}}

    hass.states.async_set("calendar.noa_timetable", "off")
    hass.services.async_register(
        "calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY
    )
    await async_update_entity(hass, "sensor.noa_tomorrow_schedule")
    state = hass.states.get("sensor.noa_tomorrow_schedule")
    assert "להביא בגדי ספורט" in state.attributes["notes"]
    assert [x["title"] for x in state.attributes["lessons"]] == ["היסטוריה"]


async def test_site_down_after_success_is_unavailable_then_recovers(hass, setup, aioclient_mock):
    await setup()
    _mock_site(aioclient_mock, exc=aiohttp.ClientError())
    await _refresh(hass)
    assert hass.states.get("calendar.noa_school_lessons").state == "unavailable"
    assert hass.states.get("sensor.noa_tomorrow_schedule").state == "unavailable"
    _mock_site(aioclient_mock)
    await _refresh(hass)
    assert hass.states.get("calendar.noa_school_lessons").state != "unavailable"
    assert hass.states.get("sensor.noa_tomorrow_schedule").state == "1"


async def test_empty_weeks_are_valid_and_raise_no_repair(hass, setup):
    entry = await setup(regular={}, changed={})
    assert hass.states.get("calendar.noa_school_lessons").state == "off"
    assert hass.states.get("sensor.noa_tomorrow_schedule").state == "0"
    assert _issue(hass, entry) is None


async def test_missing_group_raises_repair_until_it_returns(hass, setup, aioclient_mock):
    gone = {**DATA, "groups": [*DATA["groups"], "פיזיקה|אבי כהן"]}
    entry = await setup(data=gone)
    assert _issue(hass, entry) is not None
    physics = lesson("פיזיקה", "אבי כהן")
    rows = {1: {0: MATH + physics, 1: MATH}, 2: {1: HIST}}
    _mock_site(aioclient_mock, regular=rows, changed=rows)
    await _refresh(hass)
    assert _issue(hass, entry) is None


async def test_no_school_address_means_no_school_calendar(hass, setup):
    await setup(
        data={k: v for k, v in DATA.items() if k not in ("school_url", "groups")}
        | {"timetable_calendar": "calendar.noa_timetable"}
    )
    assert hass.states.get("calendar.noa_school_lessons") is None


async def test_clearing_the_address_in_options_removes_the_calendar(hass, setup):
    entry = await setup()
    assert hass.states.get("calendar.noa_school_lessons") is not None
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    keep = {k: v for k, v in DATA.items() if k not in ("child_name", "school_url", "groups")}
    await hass.config_entries.options.async_configure(
        flow["flow_id"], keep | {"timetable_calendar": "calendar.noa_timetable"}
    )
    await hass.async_block_till_done()
    assert hass.states.get("calendar.noa_school_lessons") is None


async def test_school_day_sensors_take_times_from_the_site(hass, setup):
    await setup()
    today = hass.states.get("sensor.noa_school_today").attributes
    assert (today["starts_at"], today["ends_at"]) == ("09:00", "09:45")
    tomorrow = hass.states.get("sensor.noa_school_tomorrow").attributes
    assert tomorrow["starts_at"] == "10:00"  # the first period is cancelled


async def test_site_down_clears_the_times(hass, setup, aioclient_mock):
    await setup()
    _mock_site(aioclient_mock, exc=aiohttp.ClientError())
    await _refresh(hass)
    tomorrow = hass.states.get("sensor.noa_school_tomorrow")
    assert tomorrow.state == "school"  # the Ministry status does not depend on the site
    assert (tomorrow.attributes["starts_at"], tomorrow.attributes["ends_at"]) == (None, None)
