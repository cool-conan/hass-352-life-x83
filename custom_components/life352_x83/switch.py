"""Display-light switch for the 352 X83."""

from __future__ import annotations

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import X83Entity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([X83LightSwitch(hass.data[DOMAIN][entry.entry_id], entry)])


class X83LightSwitch(X83Entity, SwitchEntity):
    """Expose the display light without optimistic updates."""

    _attr_translation_key = "light"
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "light")

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.light if self.coordinator.data else None

    @property
    def available(self) -> bool:
        return bool(
            super().available
            and self.coordinator.data
            and self.coordinator.data.online
        )

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_light(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_light(False)
