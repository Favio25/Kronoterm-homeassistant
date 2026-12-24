"""
Kronoterm Modbus TCP - Read Operations.

Contains read helper methods for the Modbus coordinator.
Extracted from modbus_coordinator.py for better organization.
"""

from typing import Any, Optional


class ModbusReadMixin:
    """Mixin class for Modbus cached-data read helpers."""

    def get_register_value(self, address: int) -> Optional[Any]:
        """Get current value of a register from cached data by address.

        Args:
            address: Modbus register address

        Returns:
            Register value from cache, or None if not found
        """
        if not self.data:
            return None

        # Data is in format: {"main": {"ModbusReg": [...]}}
        modbus_reg_list = (self.data.get("main") or {}).get("ModbusReg", [])
        for reg in modbus_reg_list:
            if reg.get("address") == address:
                return reg.get("value")

        return None
