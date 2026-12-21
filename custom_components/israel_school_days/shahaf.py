"""Fetching a school's public Shahaf class pages, shared by children with the same address."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .shahaf_parser import ShahafPageError, Week, parse_week

_LOGGER = logging.getLogger(__name__)
SHAHAF_REFRESH = timedelta(minutes=15)
_HOST = re.compile(r"^[a-z0-9-]+\.shahaf\.site$")


def parse_address(address: str) -> tuple[str, str]:
    """("https://school.shahaf.site", "7") from a pasted class address; ValueError otherwise."""
    url = urlsplit(address.strip())
    host = (url.hostname or "").lower()
    if url.scheme != "https" or not _HOST.match(host) or url.username or url.password:
        raise ValueError("not a https://<school>.shahaf.site address")
    try:
        has_port = url.port is not None
    except ValueError:
        has_port = True
    if has_port:
        raise ValueError("port not allowed")
    cls = (parse_qs(url.query).get("cls") or [""])[0]
    if not cls.isdigit():
        raise ValueError("missing class number")
    return f"https://{host}", cls


async def fetch_week(hass: HomeAssistant, base: str, cls: str, tab: str, week: int) -> Week:
    """One page. Raises ShahafPageError, aiohttp.ClientError or TimeoutError."""
    session = async_get_clientsession(hass)
    async with session.get(
        f"{base}/?cls={cls}&tab={tab}&week={week}", timeout=aiohttp.ClientTimeout(total=30)
    ) as resp:
        resp.raise_for_status()
        text = await resp.text()
    return parse_week(text, cls, dt_util.now().date())


class ShahafCoordinator(DataUpdateCoordinator[list[tuple[Week, Week]]]):
    """[(regular, changed)] for this week and next."""

    def __init__(self, hass: HomeAssistant, base: str, cls: str) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=None,
            name=f"{DOMAIN} {base} {cls}",
            update_interval=SHAHAF_REFRESH,
        )
        self.base, self.cls = base, cls

    async def _async_update_data(self) -> list[tuple[Week, Week]]:
        try:
            return [
                (
                    await fetch_week(self.hass, self.base, self.cls, "timetable", week),
                    await fetch_week(self.hass, self.base, self.cls, "changestable", week),
                )
                for week in (0, 1)
            ]
        except (ShahafPageError, aiohttp.ClientError, TimeoutError) as err:
            raise UpdateFailed(f"Could not read the school page: {err!r}") from err


def _cache(hass: HomeAssistant) -> dict[tuple[str, str], ShahafCoordinator]:
    return hass.data.setdefault(DOMAIN, {}).setdefault("shahaf", {})


async def async_get_coordinator(hass: HomeAssistant, address: str) -> ShahafCoordinator:
    key = parse_address(address)
    cache = _cache(hass)
    async with hass.data[DOMAIN].setdefault("shahaf_lock", asyncio.Lock()):
        if key not in cache:
            coordinator = ShahafCoordinator(hass, *key)
            # Not first_refresh: a site outage must not fail the setup of the entry.
            await coordinator.async_refresh()
            cache[key] = coordinator
    return cache[key]


async def async_release(hass: HomeAssistant, addresses_in_use: list[str]) -> None:
    """Stop the coordinators no remaining entry uses."""
    keep = set()
    for address in addresses_in_use:
        try:
            keep.add(parse_address(address))
        except ValueError:
            continue
    cache = _cache(hass)
    for key in [k for k in cache if k not in keep]:
        await cache.pop(key).async_shutdown()
