import aiohttp
import pytest
from homeassistant.core import SupportsResponse
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.israel_school_days.const import DATASET_URLS, DOMAIN

DATA = {
    "child_name": "Noa",
    "track": "state",
    "level": "elementary",
    "days_per_week": "5",
    "timetable_calendar": "calendar.noa_timetable",
    "observes_fasts": False,
}


def _timetable(day: str):
    return [
        {"start": f"{day}T09:00:00+02:00", "end": f"{day}T09:45:00+02:00", "summary": "מתמטיקה"},
        {"start": f"{day}T08:00:00+02:00", "end": f"{day}T08:45:00+02:00", "summary": "אנגלית"},
        {"start": day, "end": day, "summary": "להביא בגדי ספורט"},
    ]


@pytest.fixture
async def setup(hass, aioclient_mock, freezer):
    """Offline dataset (bundled copy), Israel time, a fake timetable calendar."""
    for url in DATASET_URLS:
        aioclient_mock.get(url, exc=aiohttp.ClientError())
    await hass.config.async_set_time_zone("Asia/Jerusalem")

    async def _go(now: str, with_calendar: bool = True):
        freezer.move_to(now)
        if with_calendar:
            hass.states.async_set("calendar.noa_timetable", "off")

            async def get_events(call):
                day = call.data["start_date_time"].date().isoformat()
                return {"calendar.noa_timetable": {"events": _timetable(day)}}

            hass.services.async_register(
                "calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY
            )
        entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="noa", title="Noa")
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _go


async def test_sensors_on_chanukah(hass, setup):
    await setup("2026-12-06T20:00:00+02:00")  # Sunday 26 Kislev 5787
    today = hass.states.get("sensor.noa_school_today")
    tomorrow = hass.states.get("sensor.noa_school_tomorrow")
    assert today.state == "no_school" and today.attributes["reason"] == "חנוכה"
    assert tomorrow.state == "no_school" and tomorrow.attributes["source"] == "official"
    schedule = hass.states.get("sensor.noa_tomorrow_schedule")
    assert schedule.state == "0" and schedule.attributes["lessons"] == []
    assert schedule.attributes["notes"] == ["להביא בגדי ספורט"]


async def test_schedule_on_regular_day(hass, setup):
    await setup("2026-11-08T20:00:00+02:00")  # Sunday evening; Monday 9 Nov is a regular day
    schedule = hass.states.get("sensor.noa_tomorrow_schedule")
    assert schedule.state == "2"
    assert [x["title"] for x in schedule.attributes["lessons"]] == ["אנגלית", "מתמטיקה"]
    assert (
        schedule.attributes["first_start"] == "08:00" and schedule.attributes["last_end"] == "09:45"
    )
    assert hass.states.get("sensor.noa_school_tomorrow").state == "school"


async def test_missing_timetable_calendar(hass, setup):
    await setup("2026-11-08T20:00:00+02:00", with_calendar=False)
    assert hass.states.get("sensor.noa_school_tomorrow").state == "school"
    assert hass.states.get("sensor.noa_tomorrow_schedule").state == "unavailable"


async def test_vacation_calendar(hass, setup):
    await setup("2026-12-01T10:00:00+02:00")
    state = hass.states.get("calendar.noa_school_vacations")
    assert state is not None and state.attributes["message"] == "חנוכה"  # next vacation


async def test_unload(hass, setup):
    entry = await setup("2026-11-08T20:00:00+02:00")
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert DOMAIN not in hass.data or "coordinator" not in hass.data[DOMAIN]


async def test_coordinator_survives_first_child_unload(hass, setup, aioclient_mock):
    first = await setup("2026-11-08T20:00:00+02:00")
    second = MockConfigEntry(
        domain=DOMAIN, data={**DATA, "child_name": "Ari"}, unique_id="ari", title="Ari"
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(first.entry_id)
    coordinator = hass.data[DOMAIN]["coordinator"]
    calls = aioclient_mock.call_count
    await coordinator.async_refresh()
    assert aioclient_mock.call_count > calls  # still downloading for the remaining child


async def test_timetable_backend_error_makes_schedule_unavailable(hass, setup):
    await setup("2026-11-08T20:00:00+02:00")
    assert hass.states.get("sensor.noa_tomorrow_schedule").state == "2"  # working first

    async def broken(call):
        raise ValueError("backend exploded")

    hass.services.async_register(
        "calendar", "get_events", broken, supports_response=SupportsResponse.ONLY
    )
    from homeassistant.helpers.entity_component import async_update_entity

    await async_update_entity(hass, "sensor.noa_tomorrow_schedule")
    await hass.async_block_till_done()
    assert (
        hass.states.get("sensor.noa_tomorrow_schedule").state == "unavailable"
    )  # not yesterday's lessons


async def test_synthetic_reasons_follow_ha_language(hass, setup):
    hass.config.language = "he"
    await setup("2026-12-03T20:00:00+02:00")  # Thursday evening: tomorrow is Friday, 5-day school
    tomorrow = hass.states.get("sensor.noa_school_tomorrow")
    assert tomorrow.attributes["reason"] == "סוף שבוע"
    assert tomorrow.attributes["reason_key"] == "weekend"


async def test_synthetic_reasons_default_to_english(hass, setup):
    await setup("2026-12-03T20:00:00+02:00")
    tomorrow = hass.states.get("sensor.noa_school_tomorrow")
    assert tomorrow.attributes["reason"] == "Weekend"
    assert hass.states.get("sensor.noa_school_today").attributes["reason_key"] is None


async def test_closure_names_pass_through(hass, setup):
    await setup("2026-12-06T20:00:00+02:00")
    attrs = hass.states.get("sensor.noa_school_today").attributes
    assert attrs["reason"] == "חנוכה" and attrs["reason_key"] is None


def _times(hass, entity):
    attrs = hass.states.get(entity).attributes
    return attrs["starts_at"], attrs["ends_at"]


async def test_school_day_sensors_show_start_and_end_from_timetable(hass, setup):
    await setup("2026-11-09T07:00:00+02:00")  # Monday, a regular day; so is Tuesday
    assert _times(hass, "sensor.noa_school_today") == ("08:00", "09:45")
    assert _times(hass, "sensor.noa_school_tomorrow") == ("08:00", "09:45")


async def test_no_school_means_no_times(hass, setup):
    await setup("2026-12-06T20:00:00+02:00")  # Chanukah
    assert _times(hass, "sensor.noa_school_today") == (None, None)


async def test_no_timetable_means_no_times(hass, setup):
    await setup("2026-11-09T07:00:00+02:00", with_calendar=False)
    assert _times(hass, "sensor.noa_school_today") == (None, None)


@pytest.mark.parametrize(("last_lesson_end", "expected"), [("12:15", "12:00"), ("11:45", "11:45")])
async def test_short_day_ends_no_later_than_the_cut_off(hass, setup, last_lesson_end, expected):
    await setup("2027-05-11T07:00:00+03:00")  # Yom HaZikaron: school ends at 12:00

    async def get_events(call):
        event = {
            "start": "2027-05-11T11:00:00+03:00",
            "end": f"2027-05-11T{last_lesson_end}:00+03:00",
            "summary": "מתמטיקה",
        }
        return {"calendar.noa_timetable": {"events": [event]}}

    hass.services.async_register(
        "calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY
    )
    from homeassistant.helpers.entity_component import async_update_entity

    await async_update_entity(hass, "sensor.noa_school_today")
    assert _times(hass, "sensor.noa_school_today") == ("11:00", expected)
