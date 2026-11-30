"""Native air-purifier fan entity for the 352 X83."""

from __future__ import annotations

import math

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.percentage import (
    percentage_to_ranged_value,
    ranged_value_to_percentage,
)

from .const import DOMAIN
from .entity import X83Entity

SPEED_RANGE = (1, 6)
MODE_TO_PRESET = {1: "auto", 2: "turbo", 3: "sleep", 5: None}
PRESET_TO_MODE = {preset: mode for mode, preset in MODE_TO_PRESET.items() if preset}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([X83AirPurifierFan(hass.data[DOMAIN][entry.entry_id], entry)])


class X83AirPurifierFan(X83Entity, FanEntity):
    """Expose the X83 as one native Home Assistant air-purifier fan."""

    _attr_translation_key = "air_purifier"
    _attr_speed_count = 6
    _attr_preset_modes = ["auto", "turbo", "sleep"]
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "air_purifier")

    @property
    def available(self) -> bool:
        # Keep the recovery action reachable after a transient refresh failure
        # or an explicit offline response. Controls still require readback.
        return self.coordinator.data is not None

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.power if self.coordinator.data else None

    @property
    def percentage(self) -> int | None:
        state = self.coordinator.data
        if state is None:
            return None
        if not state.power:
            return 0
        if state.speed not in range(SPEED_RANGE[0], SPEED_RANGE[1] + 1):
            return None
        return ranged_value_to_percentage(SPEED_RANGE, state.speed)

    @property
    def preset_mode(self) -> str | None:
        if self.coordinator.data is None:
            return None
        return MODE_TO_PRESET.get(self.coordinator.data.mode)

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs,
    ) -> None:
        if preset_mode is not None:
            # HA permits both arguments; an explicit preset wins so percentage
            # cannot immediately switch the purifier back to manual mode.
            if not self.is_on:
                await self.coordinator.async_set_power(True)
            await self.coordinator.async_set_mode(PRESET_TO_MODE[preset_mode])
            return
        if percentage is not None:
            await self.async_set_percentage(percentage)
            return
        await self.coordinator.async_set_power(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_power(False)

    async def async_set_percentage(self, percentage: int) -> None:
        if percentage == 0:
            await self.coordinator.async_set_power(False)
            return
        speed = math.ceil(percentage_to_ranged_value(SPEED_RANGE, percentage))
        await self.coordinator.async_set_manual_speed(speed)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self.coordinator.async_set_mode(PRESET_TO_MODE[preset_mode])
