# Blackmagic HyperDeck for Home Assistant

[![Tests](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/tests.yml)
[![Ruff](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/ruff.yml/badge.svg?branch=main)](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/ruff.yml)
[![Hassfest](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/hassfest.yml/badge.svg?branch=main)](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/hassfest.yml)
[![HACS](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/hacs.yml/badge.svg?branch=main)](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/hacs.yml)
[![CodeQL](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/codeql.yml)
[![Local only](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/local-only.yml/badge.svg?branch=main)](https://github.com/Videobarista/blackmagic-hyperdeck-ha/actions/workflows/local-only.yml)
[![IoT class](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FVideobarista%2Fblackmagic-hyperdeck-ha%2Fmain%2Fcustom_components%2Fblackmagic_hyperdeck%2Fmanifest.json&query=%24.iot_class&label=IoT%20class&color=41BDF5)](#local-only)
[![Quality scale: Bronze aligned](https://img.shields.io/badge/quality%20scale-Bronze%20aligned-cd7f32)](#quality-scale)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![GitHub release](https://img.shields.io/github/v/release/Videobarista/blackmagic-hyperdeck-ha)](https://github.com/Videobarista/blackmagic-hyperdeck-ha/releases)
[![License: MIT](https://img.shields.io/github/license/Videobarista/blackmagic-hyperdeck-ha)](LICENSE)

[![Open your Home Assistant instance and open this repository inside HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Videobarista&repository=blackmagic-hyperdeck-ha&category=integration)

Custom integration (HACS) for Blackmagic HyperDeck disk recorders (Studio, Extreme, Shuttle, and older models) via the **HyperDeck Ethernet Protocol** (TCP port 9993).

## Features
- **Automatic discovery**: HyperDecks that announce themselves on your network show up in Home Assistant as *Discovered*, ready to add with one click.
- **Media player** entity with play / pause / stop / next / previous / seek, clip name, and a live progress bar.
- **Buttons**: Play, Stop, Record, Next clip, Previous clip, Restart clip — for custom dashboard layouts.
- **Sensors**: Current clip, Transport mode, Clip progress counting up and down (as a percentage or as timecode, see [Options](#options)), Last message (see [Deck messages](#deck-messages)), and Timecode (off by default, see [Database friendly](#database-friendly)).
- **Switches**: Loop timeline, Loop single clip.
- **Real-time updates** via the protocol's own asynchronous notifications (`notify: transport/slot/configuration`), with a light poll (every 2 s) as a supplement for the timecode — the HyperDeck deliberately isn't asked to push that as its own notification (that would send a message on every single frame and clog the connection).

## Requirements
- HyperDeck with an ethernet connection and network access (port 9993 reachable from Home Assistant).
- Home Assistant 2025.1 or newer.

## Installation (HACS)
Click the **Open in HACS** button above, or add it by hand:

1. HACS → three dots top right → *Custom repositories*.
2. Add this repository's URL, category **Integration**.
3. Install *Blackmagic HyperDeck* and restart Home Assistant.
4. Settings → Devices & Services. Decks on your network usually appear there by themselves under *Discovered*: click **Add**, choose how clip progress is shown (see [Options](#options)) and confirm.
5. Not listed? *Add integration* → **Blackmagic HyperDeck**, enter the HyperDeck's IP address (port 9993 is the default) and choose how clip progress is shown.

Manual install also works: copy `custom_components/blackmagic_hyperdeck` to your `config/custom_components/` folder.

## Options
Asked when you add a deck (also when adding a discovered one), and changeable at any time under Settings → Devices & Services → **Blackmagic HyperDeck** → *Configure* (per deck):

- **Clip progress shown as**: *Percentage* (0–100 %, the default) or *Timecode* (`HH:MM:SS`). The deck itself counts in `HH:MM:SS:FF`, but Home Assistant reads it every 2 seconds, so frames are left out.

Either way each deck gets two sensors:

| Format | Counting up | Counting down (disabled by default) |
| --- | --- | --- |
| Percentage | **Clip progress**, 0 → 100 % | **Clip progress remaining**, 100 → 0 % |
| Timecode | **Clip elapsed**, `00:00:00` → clip length | **Clip remaining**, clip length → `00:00:00` |

Enable the countdown under the device's entities when a dashboard needs it. Both sensors keep their entity IDs when you switch format, so dashboards keep working; only their names follow the choice. Timecode updates every 2 seconds while the deck plays.

Switching from *Percentage* to *Timecode* ends the sensors' long-term statistics; Home Assistant then offers to clean up the old statistics under Developer tools → Statistics.

## Discovery
HyperDecks announce themselves on the local network with mDNS (Bonjour). Home Assistant's own discovery picks that up and offers the deck under *Discovered*:

- Older decks (such as the HyperDeck Studio Pro) announce `_blackmagic._tcp`; newer ones (such as the HyperDeck Studio HD Mini) announce `_bmd_blockcfg._tcp`. Their web interface (`_http._tcp`) is deliberately not used.
- A deck is recognised by its announced name, which starts with "HyperDeck" by default. If you renamed a deck, add it by hand with its IP address.
- Nothing is contacted until you confirm: only then does the integration connect once on port 9993 to read the model name.
- Decks that are already set up, by IP address or by `.local` host name, are not offered again. A deck announced on two services is offered once.
- The deck's protocol gives no stable ID that survives an IP change, so give your decks a fixed IP address (or a DHCP reservation). If a deck does move, it is offered again under its new address; delete the old entry.

## Removal
1. Settings → Devices & Services → **Blackmagic HyperDeck** → three dots next to each HyperDeck → *Delete*.
2. In HACS, open *Blackmagic HyperDeck* → three dots → *Remove*, then restart Home Assistant.

The integration stores nothing outside its own config entries, so nothing else needs cleaning up.

## Dashboard examples
### Media control card (progress bar included)
```yaml
type: media-control
entity: media_player.hyperdeck
```

### Tile with a progress-bar feel
The `sensor.hyperdeck_clip_progress` sensor (0–100 %, whole percents) works well with a gauge or a custom bar card:
```yaml
type: gauge
entity: sensor.hyperdeck_clip_progress
min: 0
max: 100
needle: false
```

Or with [custom:bar-card](https://github.com/custom-cards/bar-card) via HACS for a real filling bar:
```yaml
type: custom:bar-card
entity: sensor.hyperdeck_clip_progress
max: 100
```

### Transport buttons
```yaml
type: horizontal-stack
cards:
  - type: button
    entity: button.hyperdeck_previous_clip
  - type: button
    entity: button.hyperdeck_play
  - type: button
    entity: button.hyperdeck_stop
  - type: button
    entity: button.hyperdeck_record
  - type: button
    entity: button.hyperdeck_next_clip
```

## How the progress bar works
The integration passes `media_position`, `media_duration`, and `media_position_updated_at` to Home Assistant; the frontend calculates the bar itself in real time. The position is only re-sent when the deck jumps (seek, clip change, play, pause, stop) or drifts more than 1.5 seconds from what the frontend expects. Position within the current clip depends on the device's own `configuration: timecode output` setting (`clip` or `timeline`) — the two use a different reference point for the timecode the protocol returns. The integration **reads** that setting on connect (and keeps it current via the matching push notification) so it always interprets the timecode correctly, but it **never changes** it itself: that setting also affects what shows on the device's own front-panel display, and that's not something that should change on you mid-use without asking.

## Notes
- **Why the Ethernet Protocol and not the REST API**: Blackmagic's newer REST API (port 80) only exists on recent firmware for the current Extreme/Shuttle/Studio line. The classic HyperDeck Ethernet Protocol on port 9993 has shipped on virtually every networked HyperDeck since around 2013, old and new alike, and was never replaced by REST, only supplemented by it. Using it keeps this integration working on older decks too. It is also deliberately limited to commands that older firmware understands (tested on a HyperDeck Studio Pro reporting protocol version 1.8).
- **Loop timeline / Loop single clip**: one loop mode, shown as two switches, so turning one on turns the other off. The media player's repeat button is the same setting (repeat all = loop timeline, repeat one = loop single clip). The protocol has no standalone command for loop: it only travels along with `play`, and the deck forgets it on stop. So the integration remembers your choice and sends it with every play from Home Assistant. While the deck plays, a switch takes effect right away; while it's stopped, the choice waits for the next play, without starting playback. Loop set on the deck itself shows up in Home Assistant as soon as the deck plays.
- **Next / previous** work like on any media player: they step to the next or previous clip, and on the last or first clip they go to the end or start of that clip. On a deck with a single clip, next jumps to its end and previous to its start.
- The timecode sensor is deliberately **not** subscribed via a push notification (it could arrive every frame); it updates via the light poll (every 2 s) instead.

## Database friendly
Home Assistant's recorder stores a database row for every change of an entity, so a value that changes on every 2-second poll quickly adds up to tens of thousands of rows a day. The integration keeps that down:

- The media player reports its playback position only when the deck jumps, not on every poll; the frontend moves the progress bar by itself in between. A deck that sits idle causes no database writes at all.
- The **Timecode** sensor is disabled by default, because it changes on every poll while the deck plays. Enable it under the device's entities if a dashboard needs it. Decks that were added before version 1.5.0 keep it enabled; disable it there by hand if you don't use it.
- **Clip progress** as a percentage is reported in whole percents. As timecode (see [Options](#options)) it changes on every poll while the deck plays, like the Timecode sensor; choose it when you need it. The countdown sensors are disabled by default.
- The timecode and clip progress are no longer repeated as media player attributes; use the sensors instead.
- Record starts recording on the active media. Be careful with the record button on shared dashboards.
- When the deck is unreachable (powered off, unplugged, network down), the media player shows **Off** rather than the grey "Unavailable" badge - a HyperDeck being off is an expected, normal state, not an integration error. This also applies when the deck is already off while Home Assistant starts: setup does not fail, and the integration keeps reconnecting every 10 seconds in the background. Buttons, switches, and sensors show as unavailable while disconnected, since there's nothing to press or display for those. Going offline and coming back are each logged once at info level, not as errors.
- Works fine with no media inserted: on at least one real deck, the "no disk" condition ("105 no disk") can be returned by more than one status query during setup, depending on firmware/state - not just "clips get". Every query used during setup and polling tolerates this and falls back to an empty/default value rather than failing.
- Pressing a control (play, record, seek, ...) that the deck rejects outright - most commonly "105 no disk" with no media inserted - never produces an ERROR-level traceback; the deck's answer shows in the **Last message** sensor instead (see below).

## Deck messages
Each HyperDeck gets a diagnostic **Last message** sensor with the deck's answer to the last action sent from Home Assistant (a button, switch, media player control or automation):

- `ok` when the deck accepted it, otherwise the deck's own message, such as `105 no disk`, `107 timeline empty` or `110 no input`. The `action` attribute tells which action it was, such as `play` or `loop on`.
- Everyday answers like these only show in the sensor, so your Home Assistant log stays clean.
- Answers that point at a real fault - `100 syntax error`, `101 unsupported parameter`, `102 invalid value`, `103 unsupported`, `106 disk error`, `108 internal error` or a code the integration does not know - also appear in the Home Assistant log as a warning, so real problems and bugs stay visible.
- The background status checks (every 2 seconds) don't change the sensor, otherwise it would keep flipping on a deck without a disk. A fault answer to such a check is logged once per connection.
- **Seeking (dragging the progress bar)**: uses `goto: timecode: HH:MM:SS:FF` (absolute timeline position) rather than `goto: clip: {frame}` (clip-relative). On a real older HyperDeck (Studio Pro, protocol 1.8), the latter was rejected as "invalid value" in both a plain-integer and a timecode-string form, while `goto: clip: start` (the keyword form) worked fine - pointing at that specific sub-command rather than the value's shape. Confirmed working on real hardware with the `goto: timecode:` approach.
- The connection is a single persistent TCP session per HyperDeck; on connection loss, the integration retries every 10 seconds.

## Security
The HyperDeck Ethernet Protocol has no password and no encryption: anyone on the same network can control the deck, with or without this integration. The integration adds its own safeguards on top:

- **Outbound only**: it opens a single TCP connection to the deck on port 9993 and listens on no ports itself. No credentials are stored, and it has no external Python dependencies.
- **Command injection guard**: any command containing a line break or other control character is refused before it is sent, so a value can never smuggle in a second command.
- **Input validation**: the host must be a valid hostname or IP address, the port must be 1–65535, and seek positions are kept inside the current clip.
- **Untrusted device data**: oversized or endless responses from the deck are treated as a broken connection (the integration reconnects) instead of growing memory, and device-supplied names are cleaned and length-capped.
- **Log redaction**: debug logs replace the SSD serial number and volume name with `***`. Clip names stay visible, as they are needed for debugging.

The real protection is the network. Put HyperDecks in their own VLAN, allow only Home Assistant (and the workstations that operate the decks) to reach TCP 9993, restrict FTP and web access to those workstations or switch FTP off when unused, and block connections from the decks to other networks and the internet.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Local only
The integration only talks to your HyperDeck, never to the internet or any other service. Two automated checks back the **Local only** badge:

- `scripts/check_local_only.py` (the badge's workflow, standard library only) reads the manifest and the code: local IoT class, no cloud or webhook, no extra Python packages, no listeners or webhooks, no HTTP client at all, connections only from `api.py`, and no hard-coded internet addresses. Every address comes from your configuration.
- The tests run the real protocol client against a fake deck and record every TCP connection during the config flow, setup, polling and commands, and check that all of them go to the host and port you entered, or to the discovered deck you confirmed. A discovered deck is not contacted before you confirm it. Real network access is blocked in the tests, so anything else would fail.

Discovery uses Home Assistant's own mDNS listener on your local network; the integration itself still listens on no ports.

The **IoT class** badge shows the class declared in the manifest (`local_push`: the deck pushes changes over the local network).

This covers the integration itself; what Home Assistant does (for example its optional analytics) is up to your Home Assistant settings.

## Quality scale
This integration is aligned with the Home Assistant quality scale: **Bronze**. Home Assistant only grades core integrations, so this is a self-assessment, not an official tier. See [`quality_scale.yaml`](custom_components/blackmagic_hyperdeck/quality_scale.yaml) for the rule-by-rule status.

One deliberate deviation: the `test-before-setup` rule would make setup fail while a HyperDeck is switched off. In a production environment a powered-off deck is normal, so this integration sets up anyway and reconnects in the background instead (the connection is still verified when you first add the deck).

## License
Released under the [MIT License](LICENSE). Copyright (c) 2026 Videobarista.
Blackmagic Design, HyperDeck and Blackmagic HyperDeck are trademarks of Blackmagic
Design Pty Ltd. This project is an independent community integration and is
not affiliated with or endorsed by Blackmagic Design.
