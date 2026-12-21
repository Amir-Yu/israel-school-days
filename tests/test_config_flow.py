import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.israel_school_days.const import DATASET_URLS, DOMAIN

from .shahaf_pages import lesson, page

INPUT = {
    "child_name": "Noa",
    "track": "state",
    "level": "elementary",
    "days_per_week": "5",
    "timetable_calendar": "calendar.noa_timetable",
    "observes_fasts": False,
}


async def _start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def test_flow_creates_entry(hass):
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Noa" and result["data"] == INPUT


async def test_flow_duplicate_child_aborts(hass):
    first = await _start(hass)
    await hass.config_entries.flow.async_configure(first["flow_id"], INPUT)
    second = await _start(hass)
    result = await hass.config_entries.flow.async_configure(second["flow_id"], INPUT)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_hebrew_names_that_slugify_alike_are_distinct(hass):
    for name in ("אלי", "לי"):
        flow = await _start(hass)
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {**INPUT, "child_name": name}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY


# --- school website (Shahaf) ---------------------------------------------------------------

BASE = "https://school.shahaf.site"
ADDRESS = f"{BASE}/?cls=7"
KEY = "מתמטיקה|כהן דנה"
SCHOOL_INPUT = {k: v for k, v in INPUT.items() if k != "timetable_calendar"} | {
    "school_url": ADDRESS
}


def _site(aioclient_mock, text=None, exc=None):
    for url in DATASET_URLS:
        aioclient_mock.get(url, exc=aiohttp.ClientError())
    text = text if text is not None else page(rows={1: {0: lesson("מתמטיקה", "כהן דנה")}})
    for tab in ("timetable", "changestable"):
        for week in (0, 1):
            url = f"{BASE}/?cls=7&tab={tab}&week={week}"
            if exc:
                aioclient_mock.get(url, exc=exc)
            else:
                aioclient_mock.get(url, text=text)


async def _submit(hass, user_input):
    result = await _start(hass)
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def test_school_site_replaces_timetable_calendar(hass, aioclient_mock):
    _site(aioclient_mock)
    result = await _submit(hass, SCHOOL_INPUT)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "groups"
    (selector,) = result["data_schema"].schema.values()
    assert selector.config["options"] == [{"value": KEY, "label": "מתמטיקה — כהן דנה · ח-1 · א׳ 1"}]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"groups": [KEY]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["groups"] == [KEY] and result["data"]["school_url"] == ADDRESS
    assert not result["data"].get("timetable_calendar")


async def test_groups_are_required(hass, aioclient_mock):
    _site(aioclient_mock)
    result = await _submit(hass, SCHOOL_INPUT)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"groups": []})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "no_groups"}


@pytest.mark.parametrize(
    ("override", "site", "error"),
    [
        ({"school_url": ""}, {}, "timetable_required"),
        ({"school_url": "http://school.shahaf.site/?cls=7"}, {}, "invalid_address"),
        ({}, {"text": page(cls="18")}, "wrong_class"),
        ({}, {"exc": aiohttp.ClientError()}, "cannot_connect"),
        ({}, {"text": "<html>Unknown school site.</html>"}, "cannot_connect"),
        ({}, {"text": page(rows={})}, "no_lessons"),
    ],
)
async def test_school_form_errors(hass, aioclient_mock, override, site, error):
    _site(aioclient_mock, **site)
    result = await _submit(hass, SCHOOL_INPUT | override)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    assert result["errors"] == {"base": error}


async def test_options_clear_school_address(hass, aioclient_mock):
    _site(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=SCHOOL_INPUT | {"groups": [KEY]},
        unique_id="noa",
        title="Noa",
    )
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["step_id"] == "init"
    keep = {k: v for k, v in SCHOOL_INPUT.items() if k not in ("child_name", "school_url")}
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], keep | {"timetable_calendar": "calendar.noa_timetable"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["school_url"] == "" and entry.options["groups"] == []
    assert entry.options["timetable_calendar"] == "calendar.noa_timetable"


async def test_options_keep_address_and_repick_groups(hass, aioclient_mock):
    _site(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN, data=SCHOOL_INPUT | {"groups": ["ישן|מורה"]}, unique_id="noa", title="Noa"
    )
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    keep = {k: v for k, v in SCHOOL_INPUT.items() if k != "child_name"}
    result = await hass.config_entries.options.async_configure(flow["flow_id"], keep)
    assert result["step_id"] == "groups"
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"groups": [KEY, "ישן|מורה"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["groups"] == [KEY, "ישן|מורה"]
