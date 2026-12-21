"""Sensors for the Blackmagic HyperDeck."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HyperDeckConfigEntry
from .const import PROGRESS_PERCENT, PROGRESS_TIMECODE, progress_format
from .coordinator import HyperDeckCoordinator
from .entity import HyperDeckEntity


@dataclass(frozen=True, kw_only=True)
class HyperDeckSensorDescription(SensorEntityDescription):
    value_fn: Callable[[HyperDeckCoordinator], Any]
    attributes_fn: Callable[[HyperDeckCoordinator], dict[str, Any]] | None = None


def _timecode(c: HyperDeckCoordinator) -> str | None:
    return c.transport.get("display timecode") or c.transport.get("timecode")


def _clip_name(c: HyperDeckCoordinator) -> str | None:
    clip = c.current_clip
    name = clip.get("name") if clip else None
    # Home Assistant rejects sensor states over 255 characters.
    return name[:255] if name else None


SENSORS: tuple[HyperDeckSensorDescription, ...] = (
    HyperDeckSensorDescription(
        key="timecode",
        translation_key="timecode",
        icon="mdi:timer-outline",
        # Changes on every poll while the deck plays, and Home Assistant's
        # recorder stores each change. Off by default; enable it when a
        # dashboard needs the timecode.
        entity_registry_enabled_default=False,
        value_fn=_timecode,
    ),
    HyperDeckSensorDescription(
        key="current_clip",
        translation_key="current_clip",
        icon="mdi:filmstrip",
        value_fn=_clip_name,
    ),
    HyperDeckSensorDescription(
        key="transport_mode",
        translation_key="transport_mode",
        icon="mdi:video-switch",
        value_fn=lambda c: c.status,
    ),
    HyperDeckSensorDescription(
        # The deck's answer to the last action: "ok", or feedback such as
        # "105 no disk" that would otherwise be invisible.
        key="last_message",
        translation_key="last_message",
        icon="mdi:message-alert-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.last_message,
        attributes_fn=lambda c: {"action": c.last_action},
    ),
)

# Clip progress in the format chosen when adding the deck (or under
# Configure): a sensor counting up and one counting down. The countdown is
# disabled by default. Both formats use the same two unique IDs, so switching
# keeps the same entities (and entity IDs). Timecode changes on every poll
# while the deck plays, so each poll adds a row to the recorder; the
# percentage changes far less often.
PROGRESS_SENSORS: dict[str, tuple[HyperDeckSensorDescription, HyperDeckSensorDescription]] = {
    PROGRESS_PERCENT: (
        HyperDeckSensorDescription(
            key="clip_progress",
            translation_key="clip_progress",
            icon="mdi:progress-clock",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda c: c.clip_progress(),
        ),
        HyperDeckSensorDescription(
            key="clip_remaining",
            translation_key="clip_progress_remaining",
            icon="mdi:progress-clock",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            entity_registry_enabled_default=False,
            value_fn=lambda c: c.clip_progress_remaining(),
        ),
    ),
    PROGRESS_TIMECODE: (
        HyperDeckSensorDescription(
            key="clip_progress",
            translation_key="clip_elapsed",
            icon="mdi:timer-play-outline",
            value_fn=lambda c: c.clip_elapsed(),
        ),
        HyperDeckSensorDescription(
            key="clip_remaining",
            translation_key="clip_remaining",
            icon="mdi:timer-sand",
            entity_registry_enabled_default=False,
            value_fn=lambda c: c.clip_remaining(),
        ),
    ),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HyperDeckConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    progress = PROGRESS_SENSORS[progress_format(entry.options)]
    async_add_entities(
        HyperDeckSensor(coordinator, description) for description in (*SENSORS, *progress)
    )


class HyperDeckSensor(HyperDeckEntity, SensorEntity):
    entity_description: HyperDeckSensorDescription

    def __init__(
        self,
        coordinator: HyperDeckCoordinator,
        description: HyperDeckSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{description.key}"

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator)
