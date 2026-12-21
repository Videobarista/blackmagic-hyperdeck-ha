"""Base entity for the Blackmagic HyperDeck integration."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
import functools
import logging
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import HyperDeckCommandError, HyperDeckError, sanitize_label
from .const import DOMAIN, MANUFACTURER
from .coordinator import HyperDeckCoordinator

_LOGGER = logging.getLogger(__name__)


def _action_name(entity: Any, func: Callable[..., Any]) -> str:
    """Name an action for the "Last message" sensor, e.g. 'play' or 'loop on'."""
    name = func.__name__.removeprefix("async_").removeprefix("media_")
    description = getattr(entity, "entity_description", None)
    key = getattr(description, "key", None) or getattr(entity, "translation_key", None)
    if key and name == "press":
        name = key
    elif key and name in ("turn_on", "turn_off"):
        name = f"{key} {name.removeprefix('turn_')}"
    return name.replace("_", " ")


def suppress_command_errors[F: Callable[..., Awaitable[Any]]](func: F) -> F:
    """Turn the deck's answer to an entity action into the "Last message" sensor.

    The deck rejecting a command outright (e.g. "105 no disk" when
    pressing play/record with no media inserted) is an everyday occurrence
    for hardware like this. Left uncaught, it would reach HA's service-call
    machinery as an unhandled exception, logged as a full ERROR-level
    traceback per press. Instead the answer is shown in the "Last message"
    sensor ("ok" when accepted); answers that point at a real fault are
    also logged as a warning by the coordinator. An unreachable deck is
    logged once by the connection loop, so it stays at debug level here.
    """

    @functools.wraps(func)
    async def wrapper(self: HyperDeckEntity, *args: Any, **kwargs: Any) -> Any:
        action = _action_name(self, func)
        try:
            result = await func(self, *args, **kwargs)
        except HyperDeckCommandError as err:
            self.coordinator.async_report_action(action, err)
            return None
        except HyperDeckError as err:
            _LOGGER.debug("HyperDeck action '%s' not sent: %s", action, err)
            return None
        self.coordinator.async_report_action(action)
        return result

    return wrapper  # type: ignore[return-value]


class HyperDeckEntity(CoordinatorEntity[HyperDeckCoordinator]):
    """Common device info and coordinator wiring."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HyperDeckCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        device = coordinator.device
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer=MANUFACTURER,
            model=sanitize_label(device.get("model")) or "HyperDeck",
            sw_version=sanitize_label(device.get("software version")) or None,
        )
