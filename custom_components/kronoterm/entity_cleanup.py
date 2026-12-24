"""Entity cleanup helpers for Cloud/Modbus mode switching."""
import logging
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Unique ID suffixes for entities that only exist in Cloud API mode
CLOUD_ONLY_UNIQUE_ID_SUFFIXES = (
    "daily_CompHeating",
    "daily_CompTapWater",
    "daily_CPLoops",
    "daily_CPAddSource",
    "daily_combined_CompHeating_CompTapWater_CPLoops_CPAddSource",
    "yesterday_CompHeating",
    "yesterday_CompTapWater",
    "yesterday_CPLoops",
    "yesterday_CPAddSource",
    "yesterday_combined",
    "acknowledge_alarm",
    "reimport_energy_statistics",
    "energy_reimport_info",
)

# Unique ID suffixes for entities that only exist in Modbus TCP/RTU mode
MODBUS_ONLY_UNIQUE_ID_SUFFIXES = (
    "main_pump_status",
    "circulation_pump_0",
    "dhw_circulation_pump_1",
    "alternative_source_pump",
    "0_2040",
    "0_2041",
)


def _entries_for_config_entry(registry: er.EntityRegistry, entry_id: str):
    """Return registry entries belonging to a config entry."""
    helper = getattr(er, "async_entries_for_config_entry", None)
    if callable(helper):
        return helper(registry, entry_id)
    return [
        entry
        for entry in registry.entities.values()
        if entry and entry.config_entry_id == entry_id
    ]


async def disable_mode_specific_entities(
    hass: HomeAssistant,
    entry_id: str,
    switching_to_mode: str,
) -> None:
    """Disable entities that don't exist in the target mode.

    Args:
        hass: Home Assistant instance
        entry_id: Config entry ID
        switching_to_mode: Either "cloud" or "modbus"
    """
    registry = er.async_get(hass)

    if switching_to_mode == "cloud":
        suffixes = MODBUS_ONLY_UNIQUE_ID_SUFFIXES
        _LOGGER.info(
            "Switching to Cloud API - will disable up to %d Modbus-only entities",
            len(suffixes),
        )
    elif switching_to_mode == "modbus":
        suffixes = CLOUD_ONLY_UNIQUE_ID_SUFFIXES
        _LOGGER.info(
            "Switching to Modbus TCP - will disable up to %d Cloud-only entities",
            len(suffixes),
        )
    else:
        _LOGGER.warning("Unknown mode: %s", switching_to_mode)
        return

    target_unique_ids = {f"{entry_id}_{DOMAIN}_{suffix}" for suffix in suffixes}
    disabled_count = 0

    for entity_entry in list(_entries_for_config_entry(registry, entry_id)):
        if entity_entry.unique_id in target_unique_ids:
            if entity_entry.disabled_by != er.RegistryEntryDisabler.INTEGRATION:
                _LOGGER.debug("Disabling entity: %s", entity_entry.entity_id)
                registry.async_update_entity(
                    entity_entry.entity_id,
                    disabled_by=er.RegistryEntryDisabler.INTEGRATION,
                )
                disabled_count += 1

    if disabled_count > 0:
        _LOGGER.info(
            "Disabled %d entities that don't exist in %s mode",
            disabled_count,
            switching_to_mode,
        )


async def enable_mode_specific_entities(
    hass: HomeAssistant,
    entry_id: str,
    switching_to_mode: str,
) -> None:
    """Re-enable entities that exist in the target mode.

    Args:
        hass: Home Assistant instance
        entry_id: Config entry ID
        switching_to_mode: Either "cloud" or "modbus"
    """
    registry = er.async_get(hass)

    if switching_to_mode == "modbus":
        suffixes = MODBUS_ONLY_UNIQUE_ID_SUFFIXES
        _LOGGER.info(
            "Switching to Modbus TCP - will re-enable up to %d Modbus entities",
            len(suffixes),
        )
    elif switching_to_mode == "cloud":
        suffixes = CLOUD_ONLY_UNIQUE_ID_SUFFIXES
        _LOGGER.info(
            "Switching to Cloud API - will re-enable up to %d Cloud entities",
            len(suffixes),
        )
    else:
        _LOGGER.warning("Unknown mode: %s", switching_to_mode)
        return

    target_unique_ids = {f"{entry_id}_{DOMAIN}_{suffix}" for suffix in suffixes}
    enabled_count = 0

    for entity_entry in list(_entries_for_config_entry(registry, entry_id)):
        if entity_entry.unique_id in target_unique_ids:
            if entity_entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
                _LOGGER.debug("Re-enabling entity: %s", entity_entry.entity_id)
                registry.async_update_entity(
                    entity_entry.entity_id,
                    disabled_by=None,
                )
                enabled_count += 1

    if enabled_count > 0:
        _LOGGER.info(
            "Re-enabled %d entities for %s mode",
            enabled_count,
            switching_to_mode,
        )
