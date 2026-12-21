"""Tests for clip stepping (next/previous) and the loop modes."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.blackmagic_hyperdeck.api import HyperDeckCommandError
from custom_components.blackmagic_hyperdeck.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

PLAYING = {
    "status": "play",
    "speed": "100",
    "clip id": "1",
    "loop": "false",
    "single clip": "false",
    "video format": "1080p24",
    "timecode": "00:00:10:00",
}
STOPPED = {**PLAYING, "status": "stopped", "speed": "0"}


def _clip(clip_id: int) -> dict:
    return {
        "clip_id": clip_id,
        "name": f"Clip {clip_id}.mov",
        "start_timecode": f"00:0{clip_id - 1}:00:00",
        "duration_timecode": "00:01:00:00",
        "in_timecode": None,
        "out_timecode": None,
    }


def _entity_id(hass: HomeAssistant, platform: str, key: str, entry: MockConfigEntry) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )
    if entity_id is None:
        raise AssertionError(f"No {platform} entity with key {key}")
    return entity_id


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, deck: MagicMock) -> None:
    for name in ("play", "goto_clip_relative", "goto_clip_start", "goto_clip_end"):
        setattr(deck, name, AsyncMock())
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _press(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> None:
    await hass.services.async_call(
        "button", "press", {"entity_id": _entity_id(hass, "button", key, entry)}, blocking=True
    )


async def _switch(hass: HomeAssistant, entry: MockConfigEntry, key: str, on: bool) -> None:
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": _entity_id(hass, "switch", key, entry)},
        blocking=True,
    )


def _state(hass: HomeAssistant, entry: MockConfigEntry, platform: str, key: str) -> str:
    return hass.states.get(_entity_id(hass, platform, key, entry)).state


async def _unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_single_clip_goes_to_clip_end_and_start(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """With one clip, next goes to its end and previous to its start."""
    await _setup(hass, mock_config_entry, mock_online_deck)

    await _press(hass, mock_config_entry, "next_clip")
    mock_online_deck.goto_clip_end.assert_awaited_once()
    await _press(hass, mock_config_entry, "previous_clip")
    mock_online_deck.goto_clip_start.assert_awaited_once()
    mock_online_deck.goto_clip_relative.assert_not_awaited()
    assert _state(hass, mock_config_entry, "sensor", "last_message") == "ok"

    await _unload(hass, mock_config_entry)


async def test_steps_between_clips(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """In the middle of the timeline, next and previous step a clip."""
    mock_online_deck.get_clips = AsyncMock(return_value=[_clip(1), _clip(2), _clip(3)])
    mock_online_deck.get_transport_info = AsyncMock(return_value={**PLAYING, "clip id": "2"})
    await _setup(hass, mock_config_entry, mock_online_deck)
    player_id = _entity_id(hass, "media_player", "media_player", mock_config_entry)

    await hass.services.async_call(
        "media_player", "media_next_track", {"entity_id": player_id}, blocking=True
    )
    await hass.services.async_call(
        "media_player", "media_previous_track", {"entity_id": player_id}, blocking=True
    )
    assert [c.args for c in mock_online_deck.goto_clip_relative.await_args_list] == [(1,), (-1,)]
    mock_online_deck.goto_clip_end.assert_not_awaited()
    mock_online_deck.goto_clip_start.assert_not_awaited()

    await _unload(hass, mock_config_entry)


async def test_out_of_range_falls_back_to_clip_edge(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """When the clip list is unknown, '109 out of range' still lands on the clip edge."""
    mock_online_deck.get_clips = AsyncMock(return_value=[])
    await _setup(hass, mock_config_entry, mock_online_deck)
    mock_online_deck.goto_clip_relative = AsyncMock(
        side_effect=HyperDeckCommandError(109, "out of range")
    )

    await _press(hass, mock_config_entry, "next_clip")
    mock_online_deck.goto_clip_end.assert_awaited_once()
    await _press(hass, mock_config_entry, "previous_clip")
    mock_online_deck.goto_clip_start.assert_awaited_once()
    assert _state(hass, mock_config_entry, "sensor", "last_message") == "ok"

    await _unload(hass, mock_config_entry)


async def test_loop_chosen_while_stopped_waits_for_play(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """A stopped deck gets the loop mode with the next play, not before."""
    mock_online_deck.get_transport_info = AsyncMock(return_value=STOPPED)
    await _setup(hass, mock_config_entry, mock_online_deck)

    await _switch(hass, mock_config_entry, "single_clip", True)
    mock_online_deck.play.assert_not_awaited()
    assert _state(hass, mock_config_entry, "switch", "single_clip") == "on"
    assert _state(hass, mock_config_entry, "switch", "loop") == "off"
    player = hass.states.get(_entity_id(hass, "media_player", "media_player", mock_config_entry))
    assert player.attributes["repeat"] == "one"

    await _press(hass, mock_config_entry, "play")
    mock_online_deck.play.assert_awaited_once_with(loop=True, single_clip=True, speed=100)

    await _unload(hass, mock_config_entry)


async def test_loop_switches_are_one_mode(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """A playing deck gets the mode at once; one switch on turns the other off."""
    await _setup(hass, mock_config_entry, mock_online_deck)
    transport = dict(PLAYING)

    async def play(*, loop: bool, single_clip: bool, speed: float) -> None:
        # Like the real deck: a play command sets the flags it reports.
        transport.update(loop=str(loop).lower(), **{"single clip": str(single_clip).lower()})

    mock_online_deck.play = AsyncMock(side_effect=play)
    mock_online_deck.get_transport_info = AsyncMock(side_effect=lambda: dict(transport))

    await _switch(hass, mock_config_entry, "loop", True)
    mock_online_deck.play.assert_awaited_with(loop=True, single_clip=False, speed=100.0)
    assert _state(hass, mock_config_entry, "switch", "loop") == "on"

    await _switch(hass, mock_config_entry, "single_clip", True)
    mock_online_deck.play.assert_awaited_with(loop=True, single_clip=True, speed=100.0)
    assert _state(hass, mock_config_entry, "switch", "single_clip") == "on"
    assert _state(hass, mock_config_entry, "switch", "loop") == "off"

    # Turning off the switch that is already off changes nothing.
    calls = mock_online_deck.play.await_count
    await _switch(hass, mock_config_entry, "loop", False)
    assert mock_online_deck.play.await_count == calls

    await _switch(hass, mock_config_entry, "single_clip", False)
    mock_online_deck.play.assert_awaited_with(loop=False, single_clip=False, speed=100.0)
    assert _state(hass, mock_config_entry, "switch", "single_clip") == "off"

    await _unload(hass, mock_config_entry)


@pytest.mark.parametrize(
    ("loop", "single_clip", "expected"),
    [("true", "false", "loop"), ("true", "true", "single_clip")],
)
async def test_follows_loop_set_on_the_deck(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_online_deck: MagicMock,
    loop: str,
    single_clip: str,
    expected: str,
) -> None:
    """Loop set on the deck shows up, and a stop (which resets the flags) keeps it."""
    await _setup(hass, mock_config_entry, mock_online_deck)
    coordinator = mock_config_entry.runtime_data

    mock_online_deck.get_transport_info = AsyncMock(
        return_value={**PLAYING, "loop": loop, "single clip": single_clip}
    )
    await coordinator.async_refresh_transport()
    await hass.async_block_till_done()
    assert _state(hass, mock_config_entry, "switch", expected) == "on"

    mock_online_deck.get_transport_info = AsyncMock(return_value=STOPPED)
    await coordinator.async_refresh_transport()
    await hass.async_block_till_done()
    assert _state(hass, mock_config_entry, "switch", expected) == "on"

    await _press(hass, mock_config_entry, "play")
    mock_online_deck.play.assert_awaited_with(
        loop=True, single_clip=single_clip == "true", speed=100
    )

    await _unload(hass, mock_config_entry)


async def test_repeat_on_media_player(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_online_deck: MagicMock
) -> None:
    """Repeat all/one on the media player are the timeline and single-clip loops."""
    mock_online_deck.get_transport_info = AsyncMock(return_value=STOPPED)
    await _setup(hass, mock_config_entry, mock_online_deck)
    player_id = _entity_id(hass, "media_player", "media_player", mock_config_entry)

    await hass.services.async_call(
        "media_player", "repeat_set", {"entity_id": player_id, "repeat": "all"}, blocking=True
    )
    assert _state(hass, mock_config_entry, "switch", "loop") == "on"
    await hass.services.async_call(
        "media_player", "media_play", {"entity_id": player_id}, blocking=True
    )
    mock_online_deck.play.assert_awaited_once_with(loop=True, single_clip=False, speed=100)

    await _unload(hass, mock_config_entry)
