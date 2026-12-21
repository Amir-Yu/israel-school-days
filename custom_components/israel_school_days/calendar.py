"""Per child: read-only calendar of school vacations (closures + summer)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CONF_SCHOOL_URL, DOMAIN
from .entity import ChildEntity
from .logic import vacations
from .shahaf import ShahafCoordinator, async_get_coordinator
from .shahaf_logic import SchoolEvent

LOOKAHEAD = timedelta(days=400)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = hass.data[DOMAIN]["coordinator"]
    entities: list[ChildEntity] = [SchoolVacationsCalendar(coordinator, entry, "school_vacations")]
    if address := {**entry.data, **entry.options}.get(CONF_SCHOOL_URL):
        shahaf = await async_get_coordinator(hass, address)
        entities.append(SchoolLessonsCalendar(coordinator, entry, "school_lessons", shahaf))
    async_add_entities(entities)


class SchoolVacationsCalendar(ChildEntity, CalendarEntity):
    def _events(self, start: date, end: date) -> list[CalendarEvent]:
        return [
            CalendarEvent(start=s, end=e + timedelta(days=1), summary=self.reason_text(name))
            for s, e, name in vacations(self.coordinator.data or {}, self.calendar_key, start, end)
        ]

    @property
    def event(self) -> CalendarEvent | None:
        """The current vacation, or the next one."""
        today = self.today()
        upcoming = self._events(today, today + LOOKAHEAD)
        return upcoming[0] if upcoming else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return self._events(start_date.date(), end_date.date())


class SchoolLessonsCalendar(ChildEntity, CalendarEntity):
    """The child's own lessons, changes and exams from the school's website (this and next week)."""

    def __init__(
        self, coordinator, entry: ConfigEntry, key: str, shahaf: ShahafCoordinator
    ) -> None:
        super().__init__(coordinator, entry, key)
        self._shahaf = shahaf

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._shahaf.async_add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return super().available and self._shahaf.last_update_success

    @staticmethod
    def _convert(event: SchoolEvent) -> CalendarEvent:
        return CalendarEvent(
            start=event.start,
            end=event.end,
            summary=event.title,
            location=event.location or None,
            description=event.description or None,
        )

    @property
    def event(self) -> CalendarEvent | None:
        """The current or next lesson that is not cancelled."""
        now = dt_util.now()
        for event in self.site_events(self._shahaf):
            if event.end > now and event.kind not in ("cancelled", "notice"):
                return self._convert(event)
        return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return [
            self._convert(e)
            for e in self.site_events(self._shahaf)
            if e.end > start_date and e.start < end_date
        ]
