"""Per child: school today / tomorrow (enum) and tomorrow's lessons."""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .const import CONF_LEVEL, CONF_SCHOOL_URL, CONF_TRACK, DOMAIN
from .entity import ChildEntity
from .logic import DayStatus, Lesson, lessons_for
from .shahaf import ShahafCoordinator, async_get_coordinator

_LOGGER = logging.getLogger(__name__)
STATES = ["school", "short_day", "no_school", "unknown"]
SCHEDULE_REFRESH = timedelta(minutes=15)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN]["coordinator"]
    address = {**entry.data, **entry.options}.get(CONF_SCHOOL_URL)
    shahaf = await async_get_coordinator(hass, address) if address else None
    async_add_entities(
        [
            SchoolDaySensor(coordinator, entry, "school_today", 0),
            SchoolDaySensor(coordinator, entry, "school_tomorrow", 1),
            TomorrowScheduleSensor(coordinator, entry, "tomorrow_schedule", shahaf),
        ],
        update_before_add=True,
    )


def _hhmm(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t else None


class _DateRolloverMixin(ChildEntity):
    """Re-evaluate just after midnight, when 'today' and 'tomorrow' change."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(self.hass, self._midnight, hour=0, minute=0, second=5)
        )

    @callback
    def _midnight(self, _now: datetime) -> None:
        self.async_schedule_update_ha_state(True)


class SchoolDaySensor(_DateRolloverMixin, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES

    def __init__(self, coordinator, entry: ConfigEntry, key: str, offset_days: int) -> None:
        super().__init__(coordinator, entry, key)
        self._offset = offset_days

    @property
    def _status(self) -> DayStatus:
        return self.status(self.today() + timedelta(days=self._offset))

    @property
    def native_value(self) -> str:
        return self._status.state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        s = self._status
        return {
            "reason": self.reason_text(s.reason),
            "reason_key": s.reason_key,
            "ends_at": _hhmm(s.ends_at),
            "source": s.source,
            "track": self.config[CONF_TRACK],
            "level": self.config[CONF_LEVEL],
        }


class TomorrowScheduleSensor(_DateRolloverMixin, SensorEntity):
    _attr_should_poll = False

    def __init__(
        self,
        coordinator,
        entry: ConfigEntry,
        key: str,
        shahaf: ShahafCoordinator | None = None,
    ) -> None:
        super().__init__(coordinator, entry, key)
        self._shahaf = shahaf
        self._attrs: dict[str, Any] = {}
        self._count: int | None = None
        self._ok = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._refresh, SCHEDULE_REFRESH))
        if self._shahaf:
            self.async_on_remove(self._shahaf.async_add_listener(self._refresh))

    @callback
    def _refresh(self, _now: datetime | None = None) -> None:
        self.async_schedule_update_ha_state(True)

    @callback
    def _handle_coordinator_update(self) -> None:
        self._refresh()

    @property
    def available(self) -> bool:
        return self._ok

    @property
    def native_value(self) -> int | None:
        return self._count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def _events(self, day: date) -> list[dict] | None:
        if not self.timetable or self.hass.states.get(self.timetable) is None:
            return None
        start = dt_util.start_of_local_day(day)
        try:
            response = await self.hass.services.async_call(
                "calendar",
                "get_events",
                {"start_date_time": start, "end_date_time": start + timedelta(days=1)},
                target={"entity_id": self.timetable},
                blocking=True,
                return_response=True,
            )
        except Exception:  # noqa: BLE001 — any backend failure must not leave yesterday's lessons
            _LOGGER.debug("Reading %s failed", self.timetable, exc_info=True)
            return None
        return (response or {}).get(self.timetable, {}).get("events", [])

    def _set(self, lessons: list, notes: list[str], status: DayStatus) -> None:
        self._ok = True
        self._count = len(lessons)
        self._attrs = {
            "lessons": [
                {
                    "start": lesson.start.strftime("%H:%M"),
                    "end": lesson.end.strftime("%H:%M"),
                    "title": lesson.title,
                }
                for lesson in lessons
            ],
            "first_start": lessons[0].start.strftime("%H:%M") if lessons else None,
            "last_end": max(lesson.end for lesson in lessons).strftime("%H:%M")
            if lessons
            else None,
            "notes": notes,
            "status": status.state,
        }

    async def _update_from_site(self, day: date) -> None:
        shahaf = self._shahaf
        fetched = {d for pair in (shahaf.data or []) for week in pair for d in week.dates}
        if (
            not shahaf.last_update_success
            or not shahaf.data
            or (
                day not in fetched and day.weekday() != 5  # Saturday is not a column on the site
            )
        ):
            self._ok, self._count, self._attrs = False, None, {}
            return
        events = [e for e in self.site_events(shahaf) if e.start.date() == day]
        lessons = [
            Lesson(e.start, e.end, e.title)
            for e in events
            if e.kind in ("lesson", "maybe_cancelled", "exam", "extra")
        ]
        notes = [e.title for e in events if e.kind in ("cancelled", "maybe_cancelled", "notice")]
        for manual in await self._events(day) or []:
            if "T" not in manual["start"]:
                notes.append(manual.get("summary") or "")
        self._set(lessons, notes, self.status(day))

    async def async_update(self) -> None:
        day = self.tomorrow()
        if self._shahaf is not None:
            await self._update_from_site(day)
            return
        events = await self._events(day)
        if events is None:
            self._ok, self._count, self._attrs = False, None, {}
            return
        status = self.status(day)
        lessons, notes = lessons_for(events, status, dt_util.get_default_time_zone())
        self._set(lessons, notes, status)
