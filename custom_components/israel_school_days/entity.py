"""Shared base for one child's entities."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.translation import async_get_translations
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CHILD_NAME,
    CONF_DAYS_PER_WEEK,
    CONF_GROUPS,
    CONF_LEVEL,
    CONF_OBSERVES_FASTS,
    CONF_SCHOOL_URL,
    CONF_TIMETABLE,
    CONF_TRACK,
    DOMAIN,
)
from .coordinator import SchoolDaysDataCoordinator
from .logic import NO_DATA, SUMMER, WEEKEND, DayStatus, day_status
from .shahaf_logic import SchoolEvent, apply_ministry, build_events

if TYPE_CHECKING:
    from .shahaf import ShahafCoordinator

_REASON_KEYS = (WEEKEND, SUMMER, NO_DATA)
_REASON_PATH = "component.%s.entity.sensor.school_today.state_attributes.reason.state.%s"


class ChildEntity(CoordinatorEntity[SchoolDaysDataCoordinator]):
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: SchoolDaysDataCoordinator, entry: ConfigEntry, key: str
    ) -> None:
        super().__init__(coordinator)
        self.config = {**entry.data, **entry.options}
        self._reasons: dict[str, str] = {}
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=self.config[CONF_CHILD_NAME],
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        translations = await async_get_translations(
            self.hass, self.hass.config.language, "entity", [DOMAIN]
        )
        self._reasons = {
            k: translations[path]
            for k in _REASON_KEYS
            if (path := _REASON_PATH % (DOMAIN, k)) in translations
        }

    def reason_text(self, reason: str | None) -> str | None:
        """A reason in the user's language. Closure names from the dataset pass through unchanged."""
        return self._reasons.get(reason, reason) if reason else None

    @property
    def calendar_key(self) -> str:
        return f"{self.config[CONF_TRACK]}/{self.config[CONF_LEVEL]}"

    @property
    def timetable(self) -> str:
        """The manual timetable calendar; "" when the child has none."""
        return self.config.get(CONF_TIMETABLE) or ""

    @property
    def school_url(self) -> str:
        """The school's Shahaf class page; "" when the child has none."""
        return self.config.get(CONF_SCHOOL_URL) or ""

    def site_events(self, shahaf: ShahafCoordinator) -> list[SchoolEvent]:
        """This and next week's events for the child's groups, with vacations applied."""
        picked = set(self.config.get(CONF_GROUPS) or [])
        tz = dt_util.get_default_time_zone()
        events: list[SchoolEvent] = []
        for regular, changed in shahaf.data or []:
            events += build_events(regular, changed, picked, tz)
        return apply_ministry(events, self.status)

    def status(self, day: date) -> DayStatus:
        return day_status(
            self.coordinator.data or {},
            self.calendar_key,
            int(self.config[CONF_DAYS_PER_WEEK]),
            bool(self.config[CONF_OBSERVES_FASTS]),
            day,
        )

    @staticmethod
    def today() -> date:
        return dt_util.now().date()

    @classmethod
    def tomorrow(cls) -> date:
        return cls.today() + timedelta(days=1)
