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
            SchoolDaySensor(coordinator, entry, "school_today", 0, shahaf),
            SchoolDaySensor(coordinator, entry, "school_tomorrow", 1, shahaf),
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


class _ScheduleMixin(_DateRolloverMixin):
    """Reads one day's lessons from the school website, else from the timetable calendar."""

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

    async def _site_schedule(self, day: date) -> tuple[list[Lesson], list[str]] | None:
        shahaf = self._shahaf
        fetched = {d for pair in (shahaf.data or []) for week in pair for d in week.dates}
        if (
            not shahaf.last_update_success
            or not shahaf.data
            or (
                day not in fetched and day.weekday() != 5  # Saturday is not a column on the site
            )
        ):
            return None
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
        return lessons, notes

    async def _schedule(self, day: date) -> tuple[list[Lesson], list[str]] | None:
        """The day's lessons and notes; None when there is no schedule to read."""
        if self._shahaf is not None:
            return await self._site_schedule(day)
        events = await self._events(day)
        if events is None:
            return None
        return lessons_for(events, self.status(day), dt_util.get_default_time_zone())


def _first_start(lessons: list[Lesson]) -> time | None:
    return min(lesson.start for lesson in lessons).time() if lessons else None


def _last_end(lessons: list[Lesson]) -> time | None:
    return max(lesson.end for lesson in lessons).time() if lessons else None


class SchoolDaySensor(_ScheduleMixin, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES

    def __init__(
        self,
        coordinator,
        entry: ConfigEntry,
        key: str,
        offset_days: int,
        shahaf: ShahafCoordinator | None = None,
    ) -> None:
        super().__init__(coordinator, entry, key, shahaf)
        self._offset = offset_days
        self._lessons: list[Lesson] = []

    @property
    def _day(self) -> date:
        return self.today() + timedelta(days=self._offset)

    @property
    def _status(self) -> DayStatus:
        return self.status(self._day)

    @property
    def native_value(self) -> str:
        return self._status.state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        s = self._status
        lessons = [] if s.state == "no_school" else self._lessons
        ends_at = _last_end(lessons)
        if s.ends_at is not None:  # a short day's cut-off caps the last lesson
            ends_at = min(ends_at or s.ends_at, s.ends_at)
        return {
            "reason": self.reason_text(s.reason),
            "reason_key": s.reason_key,
            "starts_at": _hhmm(_first_start(lessons)),
            "ends_at": _hhmm(ends_at),
            "source": s.source,
            "track": self.config[CONF_TRACK],
            "level": self.config[CONF_LEVEL],
        }

    async def async_update(self) -> None:
        schedule = await self._schedule(self._day)
        self._lessons = schedule[0] if schedule else []


class TomorrowScheduleSensor(_ScheduleMixin, SensorEntity):
    def __init__(
        self,
        coordinator,
        entry: ConfigEntry,
        key: str,
        shahaf: ShahafCoordinator | None = None,
    ) -> None:
        super().__init__(coordinator, entry, key, shahaf)
        self._attrs: dict[str, Any] = {}
        self._count: int | None = None
        self._ok = False

    @property
    def available(self) -> bool:
        return self._ok

    @property
    def native_value(self) -> int | None:
        return self._count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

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
            "first_start": _hhmm(_first_start(lessons)),
            "last_end": _hhmm(_last_end(lessons)),
            "notes": notes,
            "status": status.state,
        }

    async def async_update(self) -> None:
        day = self.tomorrow()
        schedule = await self._schedule(day)
        if schedule is None:
            self._ok, self._count, self._attrs = False, None, {}
            return
        self._set(*schedule, self.status(day))
