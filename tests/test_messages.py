"""Tests for the "Last message" sensor and for what reaches the log."""

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.blackmagic_hyperdeck.api import HyperDeckCommandError
from custom_components.blackmagic_hyperdeck.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

LOGGER_NAME = "custom_components.blackmagic_hyperdeck"


def _entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    if entity_id is None:
        raise AssertionError(f"No {platform} entity with unique_id {unique_id}")
    return entity_id


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith(LOGGER_NAME) and record.levelno >= logging.WARNING
    ]


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_last_message_shows_everyday_feedback(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_online_deck: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """'105 no disk' shows in the sensor, not in the log; success resets it to ok."""
    await _setup(hass, mock_config_entry)
    entry_id = mock_config_entry.entry_id
    message_id = _entity_id(hass, "sensor", f"{entry_id}_last_message")
    play_button = _entity_id(hass, "button", f"{entry_id}_play")
    assert hass.states.get(message_id).state == "ok"

    mock_online_deck.play = AsyncMock(side_effect=HyperDeckCommandError(105, "no disk"))
    await hass.services.async_call("button", "press", {"entity_id": play_button}, blocking=True)
    state = hass.states.get(message_id)
    assert state.state == "105 no disk"
    assert state.attributes["action"] == "play"

    switch_id = _entity_id(hass, "switch", f"{entry_id}_single_clip")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id}, blocking=True)
    assert hass.states.get(message_id).attributes["action"] == "single clip on"
    assert _warnings(caplog) == []

    mock_online_deck.play = AsyncMock()
    await hass.services.async_call("button", "press", {"entity_id": play_button}, blocking=True)
    state = hass.states.get(message_id)
    assert state.state == "ok"
    assert state.attributes["action"] == "play"

    await _unload(hass, mock_config_entry)


async def test_fault_answer_is_also_logged(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_online_deck: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An answer that points at a bug ('100 syntax error') also reaches the log."""
    await _setup(hass, mock_config_entry)
    entry_id = mock_config_entry.entry_id
    message_id = _entity_id(hass, "sensor", f"{entry_id}_last_message")
    player_id = _entity_id(hass, "media_player", f"{entry_id}_media_player")

    mock_online_deck.stop = AsyncMock(side_effect=HyperDeckCommandError(100, "syntax error"))
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": player_id}, blocking=True
    )
    state = hass.states.get(message_id)
    assert state.state == "100 syntax error"
    assert state.attributes["action"] == "stop"
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "100 syntax error" in warnings[0]

    await _unload(hass, mock_config_entry)


@pytest.mark.parametrize(
    ("error", "warned"),
    [
        (HyperDeckCommandError(105, "no disk"), False),
        (HyperDeckCommandError(108, "internal error"), True),
    ],
)
async def test_status_query_rejections(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_online_deck: MagicMock,
    caplog: pytest.LogCaptureFixture,
    error: HyperDeckCommandError,
    warned: bool,
) -> None:
    """Background status queries never touch the sensor; only faults reach the log."""
    mock_online_deck.get_slot_info = AsyncMock(side_effect=error)
    await _setup(hass, mock_config_entry)
    message_id = _entity_id(hass, "sensor", f"{mock_config_entry.entry_id}_last_message")

    assert hass.states.get(message_id).state == "ok"
    warnings = _warnings(caplog)
    assert bool(warnings) is warned
    if warned:
        assert "108 internal error" in warnings[0]

    await _unload(hass, mock_config_entry)
