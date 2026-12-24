import logging
from typing import Any, Optional

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MAIN_MODE_OPTIONS

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Kronoterm select entities for different operations."""
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    _LOGGER.debug(
        "Select platform setup - Coordinator type: %s, Entry: %s",
        type(coordinator).__name__ if coordinator else "None",
        entry.entry_id,
    )

    if not coordinator:
        _LOGGER.error("Coordinator not found in hass.data[%s]", DOMAIN)
        return

    # Skip select entities for DHW cloud (not applicable)
    if getattr(coordinator, "system_type", "cloud") == "dhw":
        _LOGGER.info("Skipping select entities for DHW cloud")
        return

    # Add operational mode select (ECO/Auto/Comfort) - works for both Cloud and Modbus
    entities = [KronotermOperationalModeSelect(entry, coordinator)]
    async_add_entities(entities, update_before_add=False)


class KronotermOperationalModeSelect(CoordinatorEntity, SelectEntity):
    """Select entity for Kronoterm operational mode (ECO/Auto/Comfort).

    Works for both Cloud API and Modbus TCP coordinators:
    - Cloud: Uses main_mode via API
    - Modbus: Uses register 2013
    """

    def __init__(self, entry: ConfigEntry, coordinator: Any) -> None:
        """Initialize the operational mode select entity."""
        super().__init__(coordinator)
        self._entry = entry
        self._attr_has_entity_name = True
        self._attr_translation_key = "operational_mode"
        self._attr_unique_id = f"{entry.entry_id}_{DOMAIN}_operational_mode"
        self._attr_device_info = coordinator.shared_device_info

        # Determine if this is a Modbus coordinator
        self._is_modbus = hasattr(coordinator, "register_map") and coordinator.register_map is not None

        # MAIN_MODE_OPTIONS maps integer -> string: {0: "auto", 1: "eco", 2: "comfort"}
        self.OPTION_TO_VALUE = {v: k for k, v in MAIN_MODE_OPTIONS.items()}
        self._attr_options = list(MAIN_MODE_OPTIONS.values())

    @property
    def current_option(self) -> Optional[str]:
        """Return the current operational mode."""
        if not self.coordinator.data:
            return None

        if self._is_modbus:
            # Modbus: Prefer register 2013 (operation_program_select), fallback to 2008 (operation_program)
            modbus_list = ((self.coordinator.data or {}).get("main") or {}).get("ModbusReg", [])
            for addr in (2013, 2008):
                for reg in modbus_list:
                    if reg.get("address") == addr:
                        raw_value = reg.get("value")
                        if raw_value is None:
                            continue
                        try:
                            mode_int = int(float(raw_value))
                            return MAIN_MODE_OPTIONS.get(mode_int)
                        except (ValueError, TypeError):
                            continue
            return None

        # Cloud API: Read from main_settings
        main_settings = self.coordinator.data.get("main_settings") or {}
        advanced_settings = main_settings.get("AdvancedSettings", {})
        mode_value = advanced_settings.get("main_mode")

        # Fallback to TemperaturesAndConfig if not in AdvancedSettings
        if mode_value is None:
            temps_config = main_settings.get("TemperaturesAndConfig", {})
            mode_value = temps_config.get("main_mode")

        if mode_value is None:
            return None

        try:
            mode_int = int(mode_value)
            return MAIN_MODE_OPTIONS.get(mode_int)
        except (ValueError, TypeError):
            _LOGGER.debug("Could not parse main_mode value: %s", mode_value)
            return None

    async def async_select_option(self, option: str) -> None:
        """Set the operational mode."""
        new_mode = self.OPTION_TO_VALUE.get(option)
        if new_mode is None:
            _LOGGER.warning("Unknown operational mode option: %s", option)
            return

        if self._is_modbus:
            _LOGGER.info("Setting operational mode to %s (value %d) via Modbus register 2013", option, new_mode)
            if hasattr(self.coordinator, "write_register_by_address"):
                success = await self.coordinator.write_register_by_address(2013, new_mode)
                if not success:
                    _LOGGER.error("Failed to write operational mode to register 2013")
            else:
                _LOGGER.error("Coordinator missing write_register_by_address method")
        else:
            success = await self.coordinator.async_set_main_mode(new_mode)
            if not success:
                _LOGGER.error("Failed to set operational mode to %s", option)
