"""UI setup: one config entry per child."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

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
    LEVELS,
    TRACKS,
)
from .shahaf import fetch_week, parse_address
from .shahaf_logic import group_label, group_labels
from .shahaf_parser import ShahafPageError

_LOGGER = logging.getLogger(__name__)


def _select(options, key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=list(options), translation_key=key, mode=SelectSelectorMode.DROPDOWN
        )
    )


def _school_fields(defaults: dict[str, Any]) -> dict:
    return {
        vol.Required(CONF_TRACK, default=defaults.get(CONF_TRACK, "state")): _select(
            TRACKS, CONF_TRACK
        ),
        vol.Required(CONF_LEVEL, default=defaults.get(CONF_LEVEL, "elementary")): _select(
            LEVELS, CONF_LEVEL
        ),
        vol.Required(CONF_DAYS_PER_WEEK, default=defaults.get(CONF_DAYS_PER_WEEK, "5")): _select(
            ("5", "6"), CONF_DAYS_PER_WEEK
        ),
        # suggested_value, not default: a default would come back when the user clears the field.
        vol.Optional(
            CONF_SCHOOL_URL, description={"suggested_value": defaults.get(CONF_SCHOOL_URL) or None}
        ): TextSelector(),
        vol.Optional(
            CONF_TIMETABLE, description={"suggested_value": defaults.get(CONF_TIMETABLE) or None}
        ): EntitySelector(EntitySelectorConfig(domain="calendar")),
        vol.Required(
            CONF_OBSERVES_FASTS, default=defaults.get(CONF_OBSERVES_FASTS, False)
        ): BooleanSelector(),
    }


async def _check_school(hass, address: str) -> tuple[str | None, dict[str, str]]:
    """(error key, group key -> label from this week's timetable, or next week's if this is empty)."""
    try:
        base, cls = parse_address(address)
    except ValueError:
        return "invalid_address", {}
    try:
        labels: dict[str, str] = {}
        for week in (0, 1):
            labels = group_labels(await fetch_week(hass, base, cls, "timetable", week))
            if labels:
                break
    except ShahafPageError as err:
        return ("wrong_class" if err.reason == "wrong_class" else "cannot_connect"), {}
    except (aiohttp.ClientError, TimeoutError):
        return "cannot_connect", {}
    return (None, labels) if labels else ("no_lessons", {})


def _groups_schema(available: dict[str, str], chosen: list[str]) -> vol.Schema:
    labels = {**{k: group_label(k) for k in chosen}, **available}  # earlier picks stay listed
    selector = SelectSelector(
        SelectSelectorConfig(
            options=[{"value": k, "label": label} for k, label in labels.items()],
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )
    return vol.Schema({vol.Required(CONF_GROUPS, default=chosen): selector})


async def _validate(hass, user_input: dict[str, Any]) -> tuple[str | None, dict[str, str], dict]:
    """(error, group labels, cleaned input) for the fields shared by setup and options."""
    school = (user_input.get(CONF_SCHOOL_URL) or "").strip()
    timetable = user_input.get(CONF_TIMETABLE) or ""
    if not school and not timetable:
        return "timetable_required", {}, user_input
    cleaned = {k: v for k, v in user_input.items() if k not in (CONF_SCHOOL_URL, CONF_TIMETABLE)}
    if school:
        error, labels = await _check_school(hass, school)
        cleaned[CONF_SCHOOL_URL] = school
        if error:
            return error, {}, user_input
    else:
        labels = {}
    if timetable:
        cleaned[CONF_TIMETABLE] = timetable
    return None, labels, cleaned


class IsraelSchoolDaysConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}
        self._available: dict[str, str] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            # The name itself, not slugify(): slugify drops Hebrew letters ("אלי" and "לי" collide).
            await self.async_set_unique_id(user_input[CONF_CHILD_NAME].strip().casefold())
            self._abort_if_unique_id_configured()
            error, labels, cleaned = await _validate(self.hass, user_input)
            if not error:
                if not cleaned.get(CONF_SCHOOL_URL):
                    return self.async_create_entry(title=cleaned[CONF_CHILD_NAME], data=cleaned)
                self._pending, self._available = cleaned, labels
                return await self.async_step_groups()
            errors["base"] = error
        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_CHILD_NAME, description={"suggested_value": defaults.get(CONF_CHILD_NAME)}
                ): TextSelector(),
                **_school_fields(defaults),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_groups(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_GROUPS]:
                data = {**self._pending, CONF_GROUPS: user_input[CONF_GROUPS]}
                return self.async_create_entry(title=data[CONF_CHILD_NAME], data=data)
            errors["base"] = "no_groups"
        return self.async_show_form(
            step_id="groups", data_schema=_groups_schema(self._available, []), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return IsraelSchoolDaysOptionsFlow()


class IsraelSchoolDaysOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._pending: dict[str, Any] = {}
        self._available: dict[str, str] = {}

    @property
    def _current(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            error, labels, cleaned = await _validate(self.hass, user_input)
            if not error:
                # "" (not absent) so that a cleared field overrides what the entry was created with.
                cleaned.setdefault(CONF_SCHOOL_URL, "")
                cleaned.setdefault(CONF_TIMETABLE, "")
                if not cleaned[CONF_SCHOOL_URL]:
                    return self.async_create_entry(data={**cleaned, CONF_GROUPS: []})
                self._pending, self._available = cleaned, labels
                return await self.async_step_groups()
            errors["base"] = error
        defaults = {**self._current, **(user_input or {})}
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(_school_fields(defaults)), errors=errors
        )

    async def async_step_groups(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_GROUPS]:
                return self.async_create_entry(
                    data={**self._pending, CONF_GROUPS: user_input[CONF_GROUPS]}
                )
            errors["base"] = "no_groups"
        chosen = list(self._current.get(CONF_GROUPS) or [])
        return self.async_show_form(
            step_id="groups", data_schema=_groups_schema(self._available, chosen), errors=errors
        )
