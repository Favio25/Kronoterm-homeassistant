import logging
import math
from datetime import timedelta
from typing import Any, Dict, List, Optional
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator
from homeassistant.components.sensor import SensorEntity, SensorStateClass, SensorDeviceClass
from homeassistant.util import dt as dt_util
from .identifiers import (
    combined_energy_unique_id,
    daily_energy_unique_id,
)

_LOGGER = logging.getLogger(__name__)

def _get_daily_energy(trend: Any, key: str) -> Optional[float]:
    """Return the current day's finite energy usage, or None if unavailable."""
    if not isinstance(trend, dict):
        return None
    arr = trend.get(key)
    if not isinstance(arr, (list, tuple)) or not arr:
        return None
    try:
        value = float(arr[-1])
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None

class KronotermDailyEnergySensor(CoordinatorEntity, SensorEntity):
    """
    Sensor that returns the current day's energy usage for a single consumption key,
    showing the accumulated value as provided by the API.
    """
    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        name: str,
        device_info: Dict[str, Any],
        data_key: str,
    ) -> None:
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_translation_key = name
        self._attr_unique_id = daily_energy_unique_id(
            coordinator.config_entry.entry_id, data_key
        )
        self._device_info = device_info
        self._data_key = data_key

        self._attr_native_unit_of_measurement = "kWh"
        self._attr_icon = "mdi:flash"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def device_info(self) -> Dict[str, Any]:
        return self._device_info

    @property
    def native_value(self) -> Optional[float]:
        consumption = (self.coordinator.data or {}).get("consumption")
        if not isinstance(consumption, dict):
            return None
        trend = consumption.get("trend_consumption")
        if not isinstance(trend, dict):
            return None
        value = _get_daily_energy(trend, self._data_key)
        return round(value, 3) if value is not None else None

class KronotermDailyEnergyCombinedSensor(CoordinatorEntity, SensorEntity):
    """
    Sensor that sums the current day's energy usage from multiple consumption keys,
    showing the accumulated combined value.
    """
    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        name: str,
        device_info: Dict[str, Any],
        data_keys: List[str],
    ) -> None:
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_translation_key = name
        self._attr_unique_id = combined_energy_unique_id(
            coordinator.config_entry.entry_id, data_keys
        )
        self._device_info = device_info
        self._data_keys = data_keys

        self._attr_native_unit_of_measurement = "kWh"
        self._attr_icon = "mdi:counter"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def device_info(self) -> Dict[str, Any]:
        return self._device_info

    @property
    def native_value(self) -> Optional[float]:
        consumption = (self.coordinator.data or {}).get("consumption")
        if not isinstance(consumption, dict):
            return None
        trend = consumption.get("trend_consumption")
        if not isinstance(trend, dict):
            return None
        values = [
            val
            for key in self._data_keys
            if (val := _get_daily_energy(trend, key)) is not None
        ]
        if not values:
            return None
        return round(sum(values), 3)


class KronotermFinalizedYesterdayEnergySensor(CoordinatorEntity, SensorEntity):
    """Expose Kronoterm's finalized value for the previous calendar day."""

    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        translation_key: str,
        device_info: Dict[str, Any],
        data_key: str,
    ) -> None:
        super().__init__(coordinator)
        self._attr_has_entity_name = True
        self._attr_translation_key = translation_key
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_kronoterm_yesterday_{data_key}"
        )
        self._attr_native_unit_of_measurement = "kWh"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_state_class = SensorStateClass.TOTAL
        self._device_info = device_info
        self._data_key = data_key

    @property
    def device_info(self) -> Dict[str, Any]:
        """Return the parent heat-pump device."""
        return self._device_info

    @property
    def native_value(self) -> Optional[float]:
        """Return yesterday's value only when it belongs to yesterday."""
        expected_date = dt_util.now().date() - timedelta(days=1)
        if getattr(self.coordinator, "previous_day_energy_date", None) != expected_date:
            return None
        values = getattr(self.coordinator, "previous_day_energy", {})
        value = values.get(self._data_key)
        return round(float(value), 3) if value is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Expose the calendar date represented by this sensor."""
        value_date = getattr(self.coordinator, "previous_day_energy_date", None)
        return {"finalized_date": value_date.isoformat()} if value_date else {}
