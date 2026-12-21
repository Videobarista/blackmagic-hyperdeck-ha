"""Tests for the Blackmagic HyperDeck config flow."""

from ipaddress import ip_address
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.blackmagic_hyperdeck.api import (
    HyperDeckConnectionError,
    HyperDeckError,
    HyperDeckResponse,
)
from custom_components.blackmagic_hyperdeck.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_PROGRESS_FORMAT,
    DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .conftest import HOST, PORT, USER_INPUT


async def test_user_flow_success(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """A reachable deck creates an entry titled after the model in its banner."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: f"  {HOST} ", CONF_PORT: PORT}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "HyperDeck Studio Pro"
    assert result["data"] == USER_INPUT
    assert result["result"].unique_id == f"{HOST}:{PORT}"
    assert result["result"].options == {CONF_PROGRESS_FORMAT: "percent"}
    mock_flow_client.connect.assert_awaited_once()
    mock_flow_client.disconnect.assert_awaited_once()
    assert len(mock_setup_entry.mock_calls) == 1


async def test_user_flow_asks_progress_format(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """The clip progress choice is part of adding a deck, not hidden in Configure."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert CONF_PROGRESS_FORMAT in result["data_schema"].schema

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_PROGRESS_FORMAT: "timecode"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == USER_INPUT
    assert result["result"].options == {CONF_PROGRESS_FORMAT: "timecode"}


async def test_user_flow_title_fallback(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """A banner without a model falls back to a host-based title."""
    mock_flow_client.connect.return_value = HyperDeckResponse(
        code=500, text="connection info", params={}
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"HyperDeck ({HOST})"


async def test_user_flow_cannot_connect_then_recovers(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """An unreachable deck shows an error; the user can retry once it is on."""
    mock_flow_client.connect.side_effect = HyperDeckConnectionError("unreachable")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}

    mock_flow_client.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_unknown_error(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """Any other HyperDeck error is reported as unknown."""
    mock_flow_client.connect.side_effect = HyperDeckError("unexpected")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}


async def test_user_flow_already_configured(
    hass: HomeAssistant,
    mock_flow_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The same host and port cannot be added twice."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_flow_client.connect.assert_not_awaited()


@pytest.mark.parametrize("host", ["   ", "10.0.0.50 extra", "bad\x00host"])
async def test_user_flow_invalid_host(
    hass: HomeAssistant, mock_flow_client: MagicMock, host: str
) -> None:
    """Empty hosts or hosts with spaces/control characters are refused."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: host, CONF_PORT: PORT}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_HOST: "invalid_host"}
    mock_flow_client.connect.assert_not_awaited()


@pytest.mark.parametrize("port", [0, -1, 70000])
async def test_user_flow_port_out_of_range(
    hass: HomeAssistant, mock_flow_client: MagicMock, port: int
) -> None:
    """Ports outside 1-65535 are rejected by the form schema."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with pytest.raises(vol.Invalid):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST, CONF_PORT: port}
        )
    mock_flow_client.connect.assert_not_awaited()


async def test_user_flow_title_is_sanitized(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """A model name with control characters or excessive length is cleaned up."""
    mock_flow_client.connect.return_value = HyperDeckResponse(
        code=500,
        text="connection info",
        params={"model": "HyperDeck\r\nStudio " + "x" * 200},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"].startswith("HyperDeckStudio ")
    assert len(result["title"]) == 64


BLACKMAGIC_SERVICE = "_blackmagic._tcp.local."
BLOCKCFG_SERVICE = "_bmd_blockcfg._tcp.local."


def _discovery(
    host: str = HOST,
    *,
    service: str = BLACKMAGIC_SERVICE,
    name: str = "HyperDeck Studio Pro",
    hostname: str = "HyperDeckStudioPro.local.",
) -> ZeroconfServiceInfo:
    """An mDNS announcement as the decks send it."""
    address = ip_address(host)
    return ZeroconfServiceInfo(
        ip_address=address,
        ip_addresses=[address],
        port=9993,
        hostname=hostname,
        type=service,
        name=f"{name}.{service}",
        properties={},
    )


@pytest.mark.parametrize(
    ("service", "name", "hostname"),
    [
        (BLACKMAGIC_SERVICE, "HyperDeck Studio Pro", "HyperDeckStudioPro.local."),
        (BLOCKCFG_SERVICE, "HyperDeck Studio HD Mini", "HyperDeck-Studio-HD-Mini.local."),
    ],
)
async def test_zeroconf_flow_success(
    hass: HomeAssistant,
    mock_flow_client: MagicMock,
    mock_setup_entry: AsyncMock,
    service: str,
    name: str,
    hostname: str,
) -> None:
    """A discovered deck is offered for confirmation and only then contacted."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_discovery(service=service, name=name, hostname=hostname),
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"name": name, "host": HOST}
    assert CONF_PROGRESS_FORMAT in result["data_schema"].schema
    mock_flow_client.connect.assert_not_awaited()

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PROGRESS_FORMAT: "timecode"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "HyperDeck Studio Pro"
    assert result["data"] == USER_INPUT
    assert result["result"].unique_id == f"{HOST}:{PORT}"
    assert result["result"].options == {CONF_PROGRESS_FORMAT: "timecode"}
    mock_flow_client.connect.assert_awaited_once()
    assert len(mock_setup_entry.mock_calls) == 1


async def test_zeroconf_confirm_cannot_connect_then_recovers(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """A discovered deck that does not answer shows an error; retry works."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )
    mock_flow_client.connect.side_effect = HyperDeckConnectionError("unreachable")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["errors"] == {"base": "cannot_connect"}

    mock_flow_client.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_zeroconf_already_configured_by_ip(
    hass: HomeAssistant,
    mock_flow_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A deck that is already set up is not offered again."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_flow_client.connect.assert_not_awaited()


async def test_zeroconf_already_configured_by_hostname(
    hass: HomeAssistant, mock_flow_client: MagicMock
) -> None:
    """A deck that was added by its .local host name is not offered again."""
    MockConfigEntry(
        domain=DOMAIN,
        title="HyperDeck Studio Pro",
        data={CONF_HOST: "HyperDeckStudioPro.local", CONF_PORT: PORT},
        unique_id=f"HyperDeckStudioPro.local:{PORT}",
        version=2,
    ).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_zeroconf_same_deck_on_two_services(
    hass: HomeAssistant, mock_flow_client: MagicMock
) -> None:
    """A deck announced on two services is offered only once."""
    first = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )
    second = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_discovery(service=BLOCKCFG_SERVICE),
    )

    assert first["type"] is FlowResultType.FORM
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_in_progress"


@pytest.mark.parametrize(
    ("host", "reason"),
    [("2001:db8::10", "not_ipv4_address"), ("169.254.10.20", "link_local_address")],
)
async def test_zeroconf_unusable_address(
    hass: HomeAssistant, mock_flow_client: MagicMock, host: str, reason: str
) -> None:
    """IPv6 and link-local announcements are ignored."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery(host)
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    mock_flow_client.connect.assert_not_awaited()


async def test_zeroconf_name_is_sanitized(
    hass: HomeAssistant, mock_flow_client: MagicMock
) -> None:
    """An announced name with control characters is cleaned before display."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_discovery(name="HyperDeck\x1b[31m Evil"),
    )

    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["name"] == "HyperDeck[31m Evil"


async def test_user_flow_wins_over_pending_discovery(
    hass: HomeAssistant, mock_flow_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """Adding a deck by hand while it is also discovered works and clears the offer."""
    discovered = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_discovery()
    )
    assert discovered["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.config_entries.flow.async_progress() == []


async def test_options_flow_sets_progress_format(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Configure offers percentage (default) and timecode."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PROGRESS_FORMAT: "timecode"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == {CONF_PROGRESS_FORMAT: "timecode"}


async def test_options_flow_maps_older_choices(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """'elapsed'/'remaining' from v1.5.0-v1.5.1 show up as timecode."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_PROGRESS_FORMAT: "remaining"}
    )
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    schema = result["data_schema"].schema
    marker = next(key for key in schema if key == CONF_PROGRESS_FORMAT)
    assert marker.default() == "timecode"


async def test_options_flow_rejects_unknown_format(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Only percentage and timecode are accepted."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_PROGRESS_FORMAT: "elapsed"}
        )
