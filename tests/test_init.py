"""Tests for setting up and unloading the Blackmagic HyperDeck integration."""

import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.blackmagic_hyperdeck.const import CONF_PROGRESS_FORMAT, DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED, STATE_OFF, STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import entity_registry as er


def _entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    if entity_id is None:
        raise AssertionError(f"No {platform} entity with unique_id {unique_id}")
    return entity_id


async def test_setup_and_unload_online(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """A reachable deck loads, reports its state and unloads cleanly."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    entry_id = mock_config_entry.entry_id
    player = hass.states.get(_entity_id(hass, "media_player", f"{entry_id}_media_player"))
    assert player.state == "playing"
    assert player.attributes["media_title"] == "Show open.mov"
    assert player.attributes["media_position"] == 10
    mode = hass.states.get(_entity_id(hass, "sensor", f"{entry_id}_transport_mode"))
    assert mode.state == "play"
    progress = hass.states.get(_entity_id(hass, "sensor", f"{entry_id}_clip_progress"))
    assert progress.state == "17"  # 10 s of a 60 s clip, in whole percents

    assert await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    mock_online_deck.disconnect.assert_awaited()


async def test_setup_with_deck_switched_off(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_offline_deck: MagicMock
) -> None:
    """A deck that is off at startup must not fail setup: it shows as off."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    entry_id = mock_config_entry.entry_id
    player = hass.states.get(_entity_id(hass, "media_player", f"{entry_id}_media_player"))
    assert player.state == STATE_OFF
    mode = hass.states.get(_entity_id(hass, "sensor", f"{entry_id}_transport_mode"))
    assert mode.state == STATE_UNAVAILABLE

    assert await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED


async def test_seek_is_kept_inside_the_clip(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """Seeking past the end lands on the clip's end; infinity is ignored."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    player_id = _entity_id(hass, "media_player", f"{mock_config_entry.entry_id}_media_player")

    await hass.services.async_call(
        "media_player",
        "media_seek",
        {"entity_id": player_id, "seek_position": 1_000_000},
        blocking=True,
    )
    # The 1-minute clip at 24 fps ends at 00:01:00:00.
    mock_online_deck.goto_timecode.assert_awaited_once_with("00:01:00:00")

    mock_online_deck.goto_timecode.reset_mock()
    # Depending on the Home Assistant version, the service schema may already
    # reject infinity; either way no seek command may reach the deck.
    with contextlib.suppress(vol.Invalid):
        await hass.services.async_call(
            "media_player",
            "media_seek",
            {"entity_id": player_id, "seek_position": float("inf")},
            blocking=True,
        )
    mock_online_deck.goto_timecode.assert_not_awaited()

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()


async def test_timecode_sensor_is_disabled_by_default(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """The timecode sensor changes every poll, so it starts disabled."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    entity_id = _entity_id(hass, "sensor", f"{mock_config_entry.entry_id}_timecode")
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(entity_id) is None

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()


class _Clock:
    """A clock the media player reads instead of the real one."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def utcnow(self) -> datetime:
        return self.now

    def tick(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _push(coordinator: Any, **transport: str) -> None:
    """Feed the coordinator transport data, as a poll or push would."""
    coordinator.async_set_updated_data(
        {**coordinator.data, "transport": {**coordinator.transport, **transport}}
    )


@pytest.mark.parametrize(
    ("status", "speed", "rate"),
    [("play", "100", 1), ("stopped", "0", 0)],
)
async def test_position_is_not_rewritten_on_every_poll(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_online_deck: MagicMock,
    status: str,
    speed: str,
    rate: int,
) -> None:
    """Playback on schedule (or a deck standing still) causes no state writes.

    Every attribute change is a row in Home Assistant's database, so the
    position may only be refreshed when the deck jumps.
    """
    mock_online_deck.get_transport_info.return_value = {
        **mock_online_deck.get_transport_info.return_value,
        "status": status,
        "speed": speed,
    }
    clock = _Clock()
    with (
        patch("custom_components.blackmagic_hyperdeck.coordinator.POLL_INTERVAL", 3600),
        patch("custom_components.blackmagic_hyperdeck.media_player.dt_util", clock),
    ):
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        coordinator = mock_config_entry.runtime_data
        player_id = _entity_id(
            hass, "media_player", f"{mock_config_entry.entry_id}_media_player"
        )
        assert hass.states.get(player_id).attributes["media_position"] == 10

        changes: list[Event] = []
        hass.bus.async_listen(
            EVENT_STATE_CHANGED,
            lambda event: changes.append(event) if event.data["entity_id"] == player_id else None,
        )
        # Five polls, 2 s apart, with the deck exactly where the frontend expects it.
        for step in range(1, 6):
            clock.tick(2)
            _push(coordinator, timecode=f"00:00:{10 + 2 * step * rate:02d}:00")
            await hass.async_block_till_done()
        assert changes == []

        # A jump (seek or clip change) is reported straight away.
        clock.tick(2)
        _push(coordinator, timecode="00:00:45:00")
        await hass.async_block_till_done()
        assert len(changes) == 1
        state = hass.states.get(player_id)
        assert state.attributes["media_position"] == 45
        assert state.attributes["media_position_updated_at"] == clock.now

        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_position_refreshes_when_playback_stops(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """Pausing freezes the reported position at the deck's real position."""
    clock = _Clock()
    with (
        patch("custom_components.blackmagic_hyperdeck.coordinator.POLL_INTERVAL", 3600),
        patch("custom_components.blackmagic_hyperdeck.media_player.dt_util", clock),
    ):
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        coordinator = mock_config_entry.runtime_data
        player_id = _entity_id(
            hass, "media_player", f"{mock_config_entry.entry_id}_media_player"
        )

        clock.tick(3)
        _push(coordinator, speed="0", timecode="00:00:13:00")
        await hass.async_block_till_done()
        state = hass.states.get(player_id)
        assert state.state == "paused"
        assert state.attributes["media_position"] == 13

        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("progress_format", "up", "up_name", "down", "down_name"),
    [
        ("percent", "17", "Clip progress", "83", "Clip progress remaining"),
        ("timecode", "00:00:10", "Clip elapsed", "00:00:50", "Clip remaining"),
        # Stored by v1.5.0/v1.5.1, now treated as timecode.
        ("remaining", "00:00:10", "Clip elapsed", "00:00:50", "Clip remaining"),
    ],
)
async def test_progress_format_option(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_online_deck: MagicMock,
    progress_format: str,
    up: str,
    up_name: str,
    down: str,
    down_name: str,
) -> None:
    """Each format gives a sensor counting up and one counting down (10 s of 60 s)."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_PROGRESS_FORMAT: progress_format}
    )
    entry_id = mock_config_entry.entry_id
    # Turn the countdown on before setup, as a user would in the entity list.
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{entry_id}_clip_remaining", config_entry=mock_config_entry
    )
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()

    counting_up = hass.states.get(_entity_id(hass, "sensor", f"{entry_id}_clip_progress"))
    assert counting_up.state == up
    assert counting_up.attributes["friendly_name"].endswith(up_name)
    counting_down = hass.states.get(_entity_id(hass, "sensor", f"{entry_id}_clip_remaining"))
    assert counting_down.state == down
    assert counting_down.attributes["friendly_name"].endswith(down_name)

    assert await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()


async def test_countdown_is_disabled_by_default(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """The counting-down sensor exists but starts disabled."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    entity_id = _entity_id(hass, "sensor", f"{mock_config_entry.entry_id}_clip_remaining")
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(entity_id) is None

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()


async def test_changing_the_option_reloads_the_sensor(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """Switching to timecode keeps the same entity, now in HH:MM:SS."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    sensor_id = _entity_id(hass, "sensor", f"{mock_config_entry.entry_id}_clip_progress")
    assert hass.states.get(sensor_id).state == "17"

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PROGRESS_FORMAT: "timecode"}
    )
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(sensor_id).state == "00:00:10"

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
