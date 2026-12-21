"""Israel School Days: is there school tomorrow, and what's on."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import CONF_CHILD_NAME, CONF_GROUPS, CONF_SCHOOL_URL, DOMAIN
from .coordinator import SchoolDaysDataCoordinator
from .shahaf import ShahafCoordinator, async_get_coordinator, async_release
from .shahaf_logic import group_label, groups_in

PLATFORMS = [Platform.SENSOR, Platform.CALENDAR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    domain_data = hass.data.setdefault(DOMAIN, {})
    if "coordinator" not in domain_data:
        coordinator = SchoolDaysDataCoordinator(hass)
        await coordinator.async_refresh()  # never fails: falls back to cache / bundled copy
        domain_data["coordinator"] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    config = {**entry.data, **entry.options}
    if address := config.get(CONF_SCHOOL_URL):
        shahaf = await async_get_coordinator(hass, address)
        _watch_groups(hass, entry, shahaf, config)
    else:
        _forget_school_calendar(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _forget_school_calendar(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The address was cleared: the calendar must go, not linger as 'unavailable'."""
    registry = er.async_get(hass)
    if entity_id := registry.async_get_entity_id(
        "calendar", DOMAIN, f"{entry.entry_id}_school_lessons"
    ):
        registry.async_remove(entity_id)


def _watch_groups(
    hass: HomeAssistant, entry: ConfigEntry, shahaf: ShahafCoordinator, config: dict
) -> None:
    """Raise a repair notice while a ticked group is nowhere on the school's timetable."""
    issue_id = f"groups_missing_{entry.entry_id}"
    picked = set(config.get(CONF_GROUPS) or [])

    @callback
    def _sync() -> None:
        if not shahaf.last_update_success or not shahaf.data:
            return  # an outage says nothing about the groups: keep whatever is shown
        regular_now = shahaf.data[0][0]
        present = set().union(*(groups_in(regular) for regular, _ in shahaf.data))
        missing = sorted(picked - present)
        # Summer or a vacation week publishes no lessons: that is not a missing group.
        if missing and regular_now.cells:
            ir.async_create_issue(
                hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="groups_missing",
                translation_placeholders={
                    "child": config[CONF_CHILD_NAME],
                    "groups": ", ".join(group_label(k) for k in missing),
                },
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, issue_id)

    entry.async_on_unload(shahaf.async_add_listener(_sync))
    entry.async_on_unload(lambda: ir.async_delete_issue(hass, DOMAIN, issue_id))
    _sync()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    others = [
        e for e in hass.config_entries.async_loaded_entries(DOMAIN) if e.entry_id != entry.entry_id
    ]
    if unloaded:
        await async_release(
            hass, [a for e in others if (a := {**e.data, **e.options}.get(CONF_SCHOOL_URL))]
        )
    if unloaded and not others:
        domain_data = hass.data.pop(DOMAIN, {})
        if coordinator := domain_data.get("coordinator"):
            await coordinator.async_shutdown()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
