"""Loop switches for the Blackmagic HyperDeck.

The Ethernet Protocol has no command that sets "loop" or "single clip" on
their own - both are parameters of "play" itself (see the "Command
Combinations" section of the protocol doc), and the deck resets them when
it stops. So the integration remembers the chosen loop mode and sends it
with every play command from Home Assistant. While the deck plays, a
switch takes effect right away (re-issuing "play" at the current speed);
while it is stopped, the choice waits for the next play.

The two switches are one loop mode, so turning one on turns the other off:

- Loop timeline: play: loop: true single clip: false (all clips, repeating)
- Loop single clip: play: loop: true single clip: true (current clip, repeating)
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HyperDeckConfigEntry
from .const import LOOP_CLIP, LOOP_OFF, LOOP_TIMELINE
from .coordinator import HyperDeckCoordinator
from .entity import HyperDeckEntity, suppress_command_errors


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HyperDeckConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            # Keys stay "loop" and "single_clip" so existing entities keep their IDs.
            HyperDeckLoopSwitch(coordinator, "loop", LOOP_TIMELINE, "mdi:repeat"),
            HyperDeckLoopSwitch(coordinator, "single_clip", LOOP_CLIP, "mdi:repeat-once"),
        ]
    )


class HyperDeckLoopSwitch(HyperDeckEntity, SwitchEntity):
    """Turn one of the deck's loop modes on or off."""

    def __init__(
        self, coordinator: HyperDeckCoordinator, key: str, mode: str, icon: str
    ) -> None:
        super().__init__(coordinator)
        self._mode = mode
        self._attr_icon = icon
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"

    @property
    def is_on(self) -> bool:
        return self.coordinator.loop_mode == self._mode

    @suppress_command_errors
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_loop_mode(self._mode)

    @suppress_command_errors
    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.coordinator.loop_mode == self._mode:
            await self.coordinator.async_set_loop_mode(LOOP_OFF)
