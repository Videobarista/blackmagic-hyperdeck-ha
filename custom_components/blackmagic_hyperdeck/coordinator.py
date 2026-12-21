"""Coordinator for the Blackmagic HyperDeck integration.

Unlike the REST-based v0.1.0, there is a single persistent TCP connection
per deck (the Ethernet Protocol is stateful and processes commands
strictly in sequence). This coordinator owns that connection's entire
lifecycle - connect, enable notifications, a light poll loop for values
that don't get pushed (mainly timecode), and reconnect-with-backoff if the
socket drops - in one background task, and feeds updates to entities via
the normal DataUpdateCoordinator listener mechanism. HA's own polling
scheduler is not used (`update_interval` is left unset); every update is
pushed in explicitly via `async_set_updated_data`.
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import (
    HyperDeckClient,
    HyperDeckCommandError,
    HyperDeckConnectionError,
    HyperDeckError,
    HyperDeckResponse,
    frames_to_timecode,
    parse_timecode_to_frames,
    parse_video_format_fps,
    sanitize_label,
)
from .const import (
    CLIPS_REFRESH_EVERY,
    CODE_OUT_OF_RANGE,
    DEFAULT_FPS,
    DOMAIN,
    FEEDBACK_CODES,
    LOOP_CLIP,
    LOOP_OFF,
    LOOP_TIMELINE,
    MESSAGE_OK,
    NOMINAL_FPS,
    PLAYING_STATUSES,
    POLL_INTERVAL,
    RECONNECT_DELAY,
)

_LOGGER = logging.getLogger(__name__)


def _bool(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"


def _hms(seconds: int) -> str:
    """Format whole seconds as HH:MM:SS."""
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class HyperDeckCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Owns the connection and holds the latest known HyperDeck state."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, host: str, port: int) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN}_{host}", config_entry=entry)
        self.client = HyperDeckClient(
            host,
            port,
            on_notification=self._on_notification,
            on_disconnected=self._on_disconnected,
        )
        self._run_task: asyncio.Task | None = None
        self._poll_count = 0
        self._unavailable_logged = False
        # The deck's answer to the last action, for the "Last message" sensor.
        self.last_message = MESSAGE_OK
        self.last_action: str | None = None
        # Status queries already warned about on this connection.
        self._warned_queries: set[str] = set()
        # Loop mode chosen in Home Assistant (or seen on the playing deck),
        # sent along with every play command.
        self.loop_mode = LOOP_OFF

    # ------------------------------------------------------------- start
    def start(self) -> None:
        if self._run_task is None or self._run_task.done():
            self._run_task = self.config_entry.async_create_background_task(
                self.hass, self._run(), name=f"{DOMAIN}_connection_{self.client.host}"
            )

    async def stop(self) -> None:
        if self._run_task is not None:
            self._run_task.cancel()
            self._run_task = None
        await self.client.disconnect()

    async def async_setup(self) -> None:
        """Try a first connect, then hand over to the background loop.

        Never raises for an unreachable deck. A HyperDeck that is powered
        off while Home Assistant starts is a normal situation, not a setup
        failure: setup always succeeds, the media player reports off and
        the other entities report unavailable, and the background loop
        keeps retrying every RECONNECT_DELAY seconds until the deck is
        reachable. The connection itself is verified once, in the config
        flow, when the deck is first added.

        Deliberately not wired as `async_config_entry_first_refresh` (the
        DataUpdateCoordinator base class method), since state never goes
        through `_async_update_data` in this push-based coordinator.
        """
        try:
            await self._connect_and_sync()
        except HyperDeckError as err:
            self._mark_unavailable(err)
        self.start()

    def _mark_unavailable(self, err: Exception | None) -> None:
        """Flag the deck as unreachable, logging that only once per outage."""
        if not self._unavailable_logged:
            _LOGGER.info("HyperDeck %s is unavailable: %s", self.client.host, err)
            self._unavailable_logged = True
        else:
            _LOGGER.debug("HyperDeck %s still unavailable: %s", self.client.host, err)
        self.last_update_success = False
        self.async_update_listeners()

    def _mark_available(self) -> None:
        """Log once when the deck comes back after an outage."""
        if self._unavailable_logged:
            _LOGGER.info("HyperDeck %s is back online", self.client.host)
            self._unavailable_logged = False

    # --------------------------------------------------------- main loop
    async def _run(self) -> None:
        while True:
            try:
                if not self.client.connected:
                    await self._connect_and_sync()
                await self._poll_loop()
            except asyncio.CancelledError:
                raise
            except HyperDeckConnectionError as err:
                self._mark_unavailable(err)
            except Exception:  # noqa: BLE001 - keep the loop alive regardless
                _LOGGER.exception("Unexpected error in HyperDeck connection loop")
                self.last_update_success = False
                self.async_update_listeners()
            await self.client.disconnect()
            await asyncio.sleep(RECONNECT_DELAY)

    async def _poll_loop(self) -> None:
        while self.client.connected:
            await asyncio.sleep(POLL_INTERVAL)
            transport = await self._fetch(
                self.client.get_transport_info(), default=None, label="transport info"
            )
            if transport is not None:
                self._merge({"transport": transport})
            self._poll_count += 1
            if self._poll_count % CLIPS_REFRESH_EVERY == 0:
                await self._refresh_clips()

    async def _fetch(self, coro, *, default: Any, label: str) -> Any:
        """Best-effort fetch: fall back to `default` rather than raising.

        For a command the deck answers but rejects outright (e.g. "105 no
        disk" with no media inserted) - confirmed on real hardware to
        trip more than just "clips get" depending on firmware/state, not
        worth guessing which query it'll be each time. Only
        HyperDeckCommandError is caught here; a genuine
        HyperDeckConnectionError (the socket itself is gone) still
        propagates, since that needs an actual reconnect, not a fallback
        value.
        """
        try:
            return await coro
        except HyperDeckCommandError as err:
            self._log_query_rejection(label, err)
            return default

    def _log_query_rejection(self, label: str, err: HyperDeckCommandError) -> None:
        """Keep everyday answers (no disk, empty timeline) out of the log.

        A fault answer (syntax error, unsupported, internal error, ...) is
        warned about once per connection and query, not on every poll.
        """
        if err.code in FEEDBACK_CODES or label in self._warned_queries:
            _LOGGER.debug("Could not fetch %s: %s", label, err)
            return
        self._warned_queries.add(label)
        _LOGGER.warning(
            "HyperDeck %s rejected the status query '%s' with \"%s\"; "
            "this points at a deck fault or an integration bug",
            self.client.host,
            label,
            sanitize_label(str(err)),
        )

    @callback
    def async_report_action(
        self, action: str, error: HyperDeckCommandError | None = None
    ) -> None:
        """Remember the deck's answer to an action for the "Last message" sensor.

        Everyday feedback ("105 no disk") only shows there. Any other
        rejection is also logged as a warning, since it points at a fault.
        """
        message = MESSAGE_OK if error is None else sanitize_label(str(error)) or MESSAGE_OK
        if error is not None and error.code not in FEEDBACK_CODES:
            _LOGGER.warning(
                "HyperDeck %s rejected '%s' with \"%s\"; "
                "this points at a deck fault or an integration bug",
                self.client.host,
                action,
                message,
            )
        elif error is not None:
            _LOGGER.debug("HyperDeck %s answered '%s' with: %s", self.client.host, action, message)
        if (message, action) == (self.last_message, self.last_action):
            return
        self.last_message = message
        self.last_action = action
        self.async_update_listeners()

    # ------------------------------------------------------ connect/sync
    async def _connect_and_sync(self) -> None:
        banner = await self.client.connect()
        try:
            # "clips"/"disk" deliberately omitted: on a real HyperDeck
            # Studio Pro, both are rejected with a syntax error - likely a
            # newer protocol addition this older firmware predates - and
            # the deck then drops the TCP connection outright shortly
            # after, so tolerating the error response isn't sufficient
            # protection. The clip list is refreshed via the periodic poll
            # instead (see CLIPS_REFRESH_EVERY), just less instantly.
            await self.client.enable_notifications(
                transport=True, slot=True, configuration=True
            )
            # "watchdog: period: {n}" deliberately NOT called: on the real
            # Studio Pro, it's consistently the last command to get a
            # clean "200 ok" right before the deck closes the connection -
            # true in two separate logs, even though the *next* command
            # differed each time ("device info" once, "transport info"
            # the other). That points at watchdog itself (possibly a
            # units bug in this old firmware - e.g. treating "30" as
            # milliseconds instead of seconds) rather than at whatever
            # command happens to follow it. Not essential either way: our
            # own poll loop (POLL_INTERVAL) already keeps the connection
            # busy far more often than any sane watchdog window would
            # require, so there's nothing to lose by skipping it.
            # "device info" deliberately NOT called here: on the same real
            # Studio Pro (protocol version 1.8, per the banner) it doesn't
            # error either - the deck just closes the connection the
            # instant it receives that command, with no response at all.
            # The banner already gives us "model" and "protocol version"
            # for free on every connect, which covers what entity.py
            # actually needs; "name"/"unique id"/"slot count"/"software
            # version" are simply not available on this firmware.
            device = dict(banner.params)
            transport = await self._fetch(
                self.client.get_transport_info(), default={}, label="transport info"
            )
            slot = await self._fetch(
                self.client.get_slot_info(), default={}, label="slot info"
            )
            configuration = await self._fetch(
                self.client.get_configuration(), default={}, label="configuration"
            )
            clips = await self._fetch(
                self.client.get_clips(), default=[], label="clips"
            )
        except HyperDeckError:
            await self.client.disconnect()
            raise
        self._sync_loop_mode(transport)
        self.async_set_updated_data(
            {
                "device": device,
                "transport": transport,
                "slot": slot,
                "configuration": configuration,
                "clips": clips,
            }
        )
        self._poll_count = 0
        self._warned_queries.clear()
        self._mark_available()

    async def async_refresh_transport(self) -> None:
        """Re-fetch transport info right away after we issue a command.

        Entities call this instead of the base class's
        `async_request_refresh()` - that goes through `_async_update_data`,
        which this coordinator never overrides, since state normally
        arrives via the connection loop's own poll/push handling instead.
        A push notification confirming our own command usually arrives
        anyway; this just avoids waiting up to POLL_INTERVAL for it.
        """
        if not self.client.connected:
            return
        try:
            transport = await self.client.get_transport_info()
        except HyperDeckError as err:
            _LOGGER.debug("Could not refresh transport info: %s", err)
            return
        self._merge({"transport": transport})

    async def _refresh_clips(self) -> None:
        try:
            clips = await self.client.get_clips()
        except HyperDeckCommandError as err:
            self._log_query_rejection("clips", err)
            return
        except HyperDeckError as err:
            _LOGGER.debug("Could not refresh clip list: %s", err)
            return
        self._merge({"clips": clips})

    def _merge(self, patch: dict[str, Any]) -> None:
        new = dict(self.data or {})
        new.update(patch)
        if "transport" in patch:
            self._sync_loop_mode(new["transport"])
        self.async_set_updated_data(new)

    # ------------------------------------------------------- notifications
    def _on_notification(self, block: HyperDeckResponse) -> None:
        """Handle an unsolicited push from the deck (runs on the event loop).

        Confirmed on real hardware: these pushes are partial - e.g. a
        "508 transport info" after a play command arrived as just
        {'status': 'play', 'speed': '100'}, omitting every other transport
        field. Merging into the existing sub-dict (rather than replacing
        it, as a naive translation of the sync "full state" responses
        would do) keeps the fields that didn't change instead of losing
        them until the next poll.
        """
        if block.text == "transport info":
            self._merge({"transport": {**self.transport, **block.params}})
        elif block.text == "slot info":
            slot = (self.data or {}).get("slot") or {}
            self._merge({"slot": {**slot, **block.params}})
        elif block.text == "configuration":
            # Not exposed as its own entity, but "timecode output" here is
            # what clip_position_frames() needs to interpret "timecode"
            # unambiguously - see that method's docstring.
            configuration = (self.data or {}).get("configuration") or {}
            self._merge({"configuration": {**configuration, **block.params}})
        elif block.text in ("clips info", "disk list"):
            # A partial "add" or full "snapshot" update; simplest and most
            # robust is to just refetch the authoritative list.
            self.hass.async_create_task(self._refresh_clips())
        # "remote info" / "connection info" pushes aren't currently
        # surfaced anywhere; ignored deliberately.

    def _on_disconnected(self, err: Exception | None) -> None:
        _LOGGER.debug("HyperDeck %s disconnected: %s", self.client.host, err)
        self._mark_unavailable(err)

    # ------------------------------------------------------------- helpers
    @property
    def transport(self) -> dict[str, str]:
        return (self.data or {}).get("transport") or {}

    @property
    def device(self) -> dict[str, str]:
        return (self.data or {}).get("device") or {}

    @property
    def status(self) -> str | None:
        return self.transport.get("status")

    @property
    def is_recording(self) -> bool:
        return self.status == "record"

    @property
    def is_playing(self) -> bool:
        """True while the deck is in a play state (also paused at speed 0)."""
        return self.status in PLAYING_STATUSES

    @property
    def loop(self) -> bool:
        """The 'loop' flag to send with play, from the remembered loop mode."""
        return self.loop_mode != LOOP_OFF

    @property
    def single_clip(self) -> bool:
        """The 'single clip' flag to send with play, from the remembered loop mode."""
        return self.loop_mode == LOOP_CLIP

    def _sync_loop_mode(self, transport: dict[str, Any]) -> None:
        """Follow what a playing deck says it does (e.g. loop set on the deck).

        A stopped deck resets loop and single clip, so its flags say nothing
        about the next play and the remembered mode is kept.
        """
        if transport.get("status") not in PLAYING_STATUSES or "loop" not in transport:
            return
        loop = _bool(transport.get("loop"))
        single_clip = _bool(transport.get("single clip"))
        if not loop:
            self.loop_mode = LOOP_OFF
        else:
            self.loop_mode = LOOP_CLIP if single_clip else LOOP_TIMELINE

    async def async_set_loop_mode(self, mode: str) -> None:
        """Remember a loop mode; a playing deck gets it right away.

        On a stopped deck it is sent with the next play command from Home
        Assistant, since the deck has no command to set it on its own.
        """
        self.loop_mode = mode
        self.async_update_listeners()
        if self.is_playing:
            await self.client.play(loop=self.loop, single_clip=self.single_clip, speed=self.speed)
            await self.async_refresh_transport()

    @property
    def speed(self) -> float:
        try:
            return float(self.transport.get("speed") or 0)
        except ValueError:
            return 0.0

    @property
    def fps(self) -> float:
        return parse_video_format_fps(self.transport.get("video format"))

    @property
    def nominal_fps(self) -> int:
        fps = self.fps
        return NOMINAL_FPS.get(fps, round(fps) or int(DEFAULT_FPS))

    @property
    def current_clip_id(self) -> int | None:
        raw = self.transport.get("clip id")
        if not raw or raw == "none":
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    def clip_by_id(self, clip_id: int | None) -> dict[str, Any] | None:
        if clip_id is None:
            return None
        for clip in (self.data or {}).get("clips") or []:
            if clip.get("clip_id") == clip_id:
                return clip
        return None

    @property
    def current_clip(self) -> dict[str, Any] | None:
        return self.clip_by_id(self.current_clip_id)

    @property
    def clips(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("clips") or []

    def clip_duration_frames(self, clip: dict[str, Any] | None = None) -> int | None:
        clip = clip if clip is not None else self.current_clip
        if clip is None:
            return None
        return parse_timecode_to_frames(clip.get("duration_timecode"), self.nominal_fps)

    @property
    def timecode_output(self) -> str | None:
        """The deck's own (read-only, never written by this integration)
        "configuration: timecode output" setting - "clip" or "timeline".
        Determines how to interpret "transport info"'s "timecode" field.
        """
        return ((self.data or {}).get("configuration") or {}).get("timecode output")

    def clip_position_frames(self) -> int | None:
        """Playback position within the current clip, in frames.

        "transport info"'s "timecode" is timeline-relative or clip-relative
        depending on the deck's own "configuration: timecode output"
        setting. This integration deliberately never *changes* that
        setting itself - it can affect what's shown on the deck's own
        front-panel display, which matters for a device used live during a
        show - but it does read it once at connect (and keep it fresh via
        the "configuration" push notification) specifically so this
        calculation doesn't have to guess: a value can legitimately fall
        within a clip's own duration whether it's already clip-relative or
        just happens to be timeline-relative and early in a long clip, so
        range-checking alone can't tell those apart.
        """
        tc_frames = parse_timecode_to_frames(self.transport.get("timecode"), self.nominal_fps)
        if tc_frames is None:
            return None
        clip = self.current_clip
        duration = self.clip_duration_frames(clip)

        if self.timecode_output == "timeline" and clip is not None:
            start_frames = parse_timecode_to_frames(clip.get("start_timecode"), self.nominal_fps)
            if start_frames is not None:
                relative = tc_frames - start_frames
                if duration:
                    relative = max(0, min(relative, duration))
                return max(0, relative)

        # "clip" mode, or setting not known yet: treat as clip-relative
        # already, clamping defensively in case it isn't.
        if duration:
            return max(0, min(tc_frames, duration))
        return tc_frames

    def clip_elapsed(self) -> str | None:
        """Time into the current clip as HH:MM:SS, counting up."""
        pos = self.clip_position_frames()
        if pos is None or not self.fps:
            return None
        return _hms(math.floor(max(0, pos) / self.fps))

    def clip_remaining(self) -> str | None:
        """Time left in the current clip as HH:MM:SS, counting down to 00:00:00."""
        pos = self.clip_position_frames()
        dur = self.clip_duration_frames()
        if pos is None or not dur or not self.fps:
            return None
        return _hms(math.ceil(max(0, dur - pos) / self.fps))

    def clip_progress_remaining(self) -> int | None:
        """What is left of the current clip as a whole percentage (100-0)."""
        progress = self.clip_progress()
        return None if progress is None else 100 - progress

    def clip_progress(self) -> int | None:
        """Progress of the current clip as a whole percentage (0-100).

        Whole percents keep the sensor from changing on every poll (and
        filling the recorder) on longer clips; a dashboard bar can't show
        finer steps anyway.
        """
        pos = self.clip_position_frames()
        dur = self.clip_duration_frames()
        if pos is None or not dur:
            return None
        return round(min(100.0, max(0.0, pos / dur * 100)))

    def seek_target_timecode(self, within_clip_frame: int) -> str:
        """Absolute timeline timecode for a clip-relative seek target.

        Used with the client's `goto_timecode()` (timeline-absolute)
        rather than `goto_clip_frame()` ("goto: clip: {n}"/timecode form),
        which real older hardware rejects outright regardless of value
        shape - see goto_clip_frame()'s docstring. Adds the current
        clip's own start position (best-effort; 0 if unknown or if the
        clip already starts the timeline) to the desired within-clip
        offset, so a single-clip timeline (the common case) seeks
        correctly with no adjustment needed, and a later clip on a
        multi-clip timeline gets a reasonable approximation.
        """
        clip = self.current_clip
        start_frames = 0
        if clip is not None:
            start_frames = (
                parse_timecode_to_frames(clip.get("start_timecode"), self.nominal_fps) or 0
            )
        return frames_to_timecode(start_frames + within_clip_frame, self.nominal_fps)

    # ------------------------------------------------------------- actions
    async def async_next_clip(self) -> None:
        """Next clip, or the end of the current clip when it is the last one."""
        await self._step_clip(1)

    async def async_previous_clip(self) -> None:
        """Previous clip, or the start of the current clip when it is the first one."""
        await self._step_clip(-1)

    async def _step_clip(self, step: int) -> None:
        """Step through the timeline like any media player.

        Newer decks answer "109 out of range" when there is no clip to step
        to, and older ones jump to the start of the current clip; both now
        go to the end (next) or start (previous) of the current clip.
        """
        to_edge = self.client.goto_clip_end if step > 0 else self.client.goto_clip_start
        ids = sorted(clip["clip_id"] for clip in self.clips)
        current = self.current_clip_id
        if ids and current is not None and current == (ids[-1] if step > 0 else ids[0]):
            await to_edge()
            return
        try:
            await self.client.goto_clip_relative(step)
        except HyperDeckCommandError as err:
            if err.code != CODE_OUT_OF_RANGE:
                raise
            await to_edge()

    async def async_restart_clip(self) -> None:
        await self.client.goto_clip_start()
