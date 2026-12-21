import aiohttp
import pytest

from custom_components.israel_school_days.shahaf import async_get_coordinator, parse_address

from .shahaf_pages import lesson, page

BASE = "https://school.shahaf.site"
ADDRESS = f"{BASE}/?cls=7"


def _mock(aioclient_mock, overrides=None):
    overrides = overrides or {}
    for tab in ("timetable", "changestable"):
        for week in (0, 1):
            url = f"{BASE}/?cls=7&tab={tab}&week={week}"
            if (tab, week) in overrides:
                kwargs = overrides[(tab, week)]
            else:
                kwargs = {"text": page(rows={1: {0: lesson("מתמטיקה", "כהן דנה")}})}
            aioclient_mock.get(url, **kwargs)


def test_parse_address():
    assert parse_address(" https://school.shahaf.site/?cls=7&tab=timetable ") == (BASE, "7")


@pytest.mark.parametrize(
    "address",
    [
        "http://school.shahaf.site/?cls=7",
        "https://shahaf.site.evil.com/?cls=1",
        "https://evilshahaf.site/?cls=1",
        "https://u@evil.com/?cls=1",
        "https://school.shahaf.site/",
        "https://school.shahaf.site/?cls=abc",
    ],
)
def test_parse_address_rejects(address):
    with pytest.raises(ValueError):
        parse_address(address)


async def test_coordinator_reads_two_weeks(hass, aioclient_mock):
    _mock(aioclient_mock)
    coordinator = await async_get_coordinator(hass, ADDRESS)
    assert coordinator.last_update_success
    assert len(coordinator.data) == 2
    assert await async_get_coordinator(hass, f"{ADDRESS}&tab=events") is coordinator
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "bad",
    [{"exc": aiohttp.ClientError()}, {"text": page(cls="18")}, {"status": 500}],
)
async def test_coordinator_fails_cleanly(hass, aioclient_mock, bad):
    _mock(aioclient_mock, {("changestable", 1): bad})
    coordinator = await async_get_coordinator(hass, ADDRESS)
    assert not coordinator.last_update_success
    await coordinator.async_shutdown()
