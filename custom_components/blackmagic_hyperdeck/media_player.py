"""Media player entity for the Blackmagic HyperDeck."""
from __future__ import annotations

from datetime import datetime
import logging
import math
from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    RepeatMode,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HyperDeckConfigEntry
from .coordinator import HyperDeckCoordinator
from .entity import HyperDeckEntity, suppress_command_errors

_LOGGER = logging.getLogger(__name__)

# Deck transport "status" values that represent some form of active
# playback (as opposed to fully stopped/idle or recording).
_PLAYING_STATUSES = {"play", "forward", "rewind", "jog", "shuttle"}

# How far (seconds) the deck's real position may drift from what the
# frontend extrapolates before the reported position is refreshed.
_POSITION_TOLERANCE = 1.5


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HyperDeckConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([HyperDeckMediaPlayer(entry.runtime_data)])


class HyperDeckMediaPlayer(HyperDeckEntity, MediaPlayerEntity):
    """The HyperDeck as a media player."""

    _attr_name = None  # use the device name
    _attr_media_content_type = MediaType.MOVIE
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.STOP
        | MediaPlayerEntityFeature.SEEK
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.PREVIOUS_TRACK
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.REPEAT_SET
    )

    def __init__(self, coordinator: HyperDeckCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_media_player"
        # Last reported (position in seconds, time, playback rate).
        self._position_ref: tuple[float, datetime, float] | None = None
        self._update_position()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_position()
        super()._handle_coordinator_update()

    def _update_position(self) -> None:
        """Refresh the reported position only when it would otherwise be wrong.

        The deck is polled every 2 seconds. Reporting a new position (and
        timestamp) on every poll would change the entity's attributes each
        time, and Home Assistant's recorder stores a database row for every
        such change: tens of thousands of rows a day per deck, even while
        it sits idle. Instead, as Home Assistant recommends, the position is
        left alone while the deck does what the frontend already assumes
        (standing still when not playing, advancing in real time while
        playing) and is only refreshed on a jump: seek, clip change, play,
        pause or stop, or a drift of more than a second and a half.
        """
        frames = self.coordinator.clip_position_frames()
        fps = self.coordinator.fps
        if frames is None or not fps:
            self._position_ref = None
            self._attr_media_position = None
            self._attr_media_position_updated_at = None
            return

        position = frames / fps
        now = dt_util.utcnow()
        # The frontend extrapolates at normal speed while the state is playing.
        rate = 1.0 if self.state == MediaPlayerState.PLAYING else 0.0
        if self._position_ref is not None:
            last_position, last_time, last_rate = self._position_ref
            expected = last_position + (now - last_time).total_seconds() * last_rate
            if rate == last_rate and abs(position - expected) <= _POSITION_TOLERANCE:
                return

        self._position_ref = (position, now, rate)
        self._attr_media_position = round(position)
        self._attr_media_position_updated_at = now

    # -------------------------------------------------------------- state
    @property
    def available(self) -> bool:
        # Deliberately always available, unlike the default
        # CoordinatorEntity behaviour (unavailable whenever
        # coordinator.last_update_success is False): a HyperDeck that's
        # merely powered off or unreachable reads more naturally as "Off"
        # than as the grey "Unavailable" badge, which normally signals a
        # genuine integration problem rather than an expected device
        # state. Buttons/switches/sensors keep the default behaviour -
        # there's nothing useful to press/show for those while
        # disconnected.
        return True

    @property
    def state(self) -> MediaPlayerState:
        c = self.coordinator
        if not c.last_update_success:
            return MediaPlayerState.OFF
        if c.is_recording:
            # media_player has no dedicated recording state; the "record"
            # sensor/attribute below carries the detail.
            return MediaPlayerState.ON
        if c.status in _PLAYING_STATUSES:
            return MediaPlayerState.PLAYING if c.speed else MediaPlayerState.PAUSED
        return MediaPlayerState.IDLE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        return {
            "recording": c.is_recording,
            "transport_status": c.status,
            "clip_id": c.current_clip_id,
            "playback_speed": c.speed,
        }

    # ----------------------------------------------------- position/media
    @property
    def media_title(self) -> str | None:
        clip = self.coordinator.current_clip
        return clip.get("name") if clip else None

    @property
    def media_duration(self) -> int | None:
        frames = self.coordinator.clip_duration_frames()
        if frames is None:
            return None
        return round(frames / self.coordinator.fps)

    # -------------------------------------------------------------- source
    @property
    def source_list(self) -> list[str] | None:
        names = [clip.get("name") or f"Clip {clip['clip_id']}" for clip in self.coordinator.clips]
        return names or None

    @property
    def source(self) -> str | None:
        clip = self.coordinator.current_clip
        return clip.get("name") if clip else None

    @suppress_command_errors
    async def async_select_source(self, source: str) -> None:
        for clip in self.coordinator.clips:
            if (clip.get("name") or f"Clip {clip['clip_id']}") == source:
                await self.coordinator.client.goto_clip_id(clip["clip_id"])
                await self.coordinator.async_refresh_transport()
                break

    # -------------------------------------------------------------- repeat
    @property
    def repeat(self) -> RepeatMode:
        c = self.coordinator
        if c.single_clip:
            return RepeatMode.ONE
        if c.loop:
            return RepeatMode.ALL
        return RepeatMode.OFF

    @suppress_command_errors
    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        # NOTE: the Ethernet Protocol has no standalone "set loop/single
        # clip" command - loop and single-clip are parameters of "play"
        # itself. We pass the deck's current speed straight through
        # (rather than defaulting to some value) so that toggling repeat
        # while stopped doesn't unexpectedly start playback.
        c = self.coordinator
        await c.client.play(
            loop=repeat in (RepeatMode.ALL, RepeatMode.ONE),
            single_clip=repeat == RepeatMode.ONE,
            speed=c.speed,
        )
        await c.async_refresh_transport()

    # ------------------------------------------------------------ commands
    @suppress_command_errors
    async def async_media_play(self) -> None:
        c = self.coordinator
        await c.client.play(loop=c.loop, single_clip=c.single_clip, speed=100)
        await c.async_refresh_transport()

    @suppress_command_errors
    async def async_media_pause(self) -> None:
        c = self.coordinator
        await c.client.play(loop=c.loop, single_clip=c.single_clip, speed=0)
        await c.async_refresh_transport()

    @suppress_command_errors
    async def async_media_stop(self) -> None:
        await self.coordinator.client.stop()
        await self.coordinator.async_refresh_transport()

    @suppress_command_errors
    async def async_media_next_track(self) -> None:
        await self.coordinator.async_next_clip()
        await self.coordinator.async_refresh_transport()

    @suppress_command_errors
    async def async_media_previous_track(self) -> None:
        await self.coordinator.async_previous_clip()
        await self.coordinator.async_refresh_transport()

    @suppress_command_errors
    async def async_media_seek(self, position: float) -> None:
        c = self.coordinator
        if not math.isfinite(position):
            _LOGGER.debug("Ignoring seek to non-finite position %s", position)
            return
        # Keep the target inside the current clip, so an out-of-range value
        # (e.g. from an automation) cannot produce an absurd timecode.
        position = max(position, 0.0)
        duration = self.media_duration
        if duration is not None:
            position = min(position, float(duration))
        frame = round(position * c.fps)
        target = c.seek_target_timecode(frame)
        await c.client.goto_timecode(target)
        await c.async_refresh_transport()
