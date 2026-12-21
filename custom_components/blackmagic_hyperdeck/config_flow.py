"""Config flow for the Blackmagic HyperDeck integration."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import (
    HyperDeckClient,
    HyperDeckConnectionError,
    HyperDeckError,
    sanitize_label,
)
from .const import CONF_HOST, CONF_PORT, DEFAULT_PORT, DOMAIN

_LOGGER = logging.getLogger(__name__)

DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Optional(CONF_PORT, default=DEFAULT_PORT): cv.port,
    }
)


def _valid_host(host: str) -> bool:
    """Accept an IP address or hostname: non-empty, no spaces or control chars."""
    return 0 < len(host) <= 253 and not any(ch.isspace() or not ch.isprintable() for ch in host)


def _normalize_host(host: str) -> str:
    """Compare host names case-insensitively and without the trailing mDNS dot."""
    return host.strip().lower().rstrip(".")


def _discovered_name(discovery_info: ZeroconfServiceInfo) -> str:
    """Return the deck's announced name, e.g. 'HyperDeck Studio Pro'."""
    name = discovery_info.name.removesuffix(discovery_info.type).rstrip(".")
    return sanitize_label(name) or "HyperDeck"


class HyperDeckConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow."""

    VERSION = 2  # bumped: v1 config entries pointed at the REST port (80)

    def __init__(self) -> None:
        """Remember a discovered deck between the discovery and confirm steps."""
        self._discovered_host = ""
        self._discovered_name = ""

    async def _async_try_connect(self, host: str, port: int) -> tuple[str, str | None]:
        """Connect once to read the banner. Return (title, error key or None)."""
        client = HyperDeckClient(host, port)
        try:
            banner = await client.connect()
            await client.disconnect()
        except HyperDeckConnectionError:
            return "", "cannot_connect"
        except HyperDeckError:
            return "", "unknown"
        return sanitize_label(banner.params.get("model")) or f"HyperDeck ({host})", None

    def _host_is_configured(self, *hosts: str) -> bool:
        """Return True when an entry already points at one of these hosts."""
        wanted = {_normalize_host(host) for host in hosts if host}
        return any(
            _normalize_host(str(entry.data.get(CONF_HOST, ""))) in wanted
            for entry in self._async_current_entries(include_ignore=False)
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]
            if not _valid_host(host):
                errors[CONF_HOST] = "invalid_host"
            else:
                # A pending discovery of the same deck must not block a manual add;
                # Home Assistant drops that discovery once this entry is created.
                await self.async_set_unique_id(f"{host}:{port}", raise_on_progress=False)
                self._abort_if_unique_id_configured()

                title, error = await self._async_try_connect(host, port)
                if error is None:
                    return self.async_create_entry(
                        title=title,
                        data={CONF_HOST: host, CONF_PORT: port},
                    )
                errors["base"] = error

        return self.async_show_form(
            step_id="user", data_schema=DATA_SCHEMA, errors=errors
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle a HyperDeck that announced itself on the local network (mDNS).

        Nothing is contacted here: the deck is only connected to after the
        user confirms it in the next step.
        """
        address = discovery_info.ip_address
        if address.version != 4:
            return self.async_abort(reason="not_ipv4_address")
        if address.is_link_local:
            return self.async_abort(reason="link_local_address")

        host = str(address)
        await self.async_set_unique_id(f"{host}:{DEFAULT_PORT}")
        self._abort_if_unique_id_configured()
        # Also skip decks that were added by host name instead of IP address.
        if self._host_is_configured(host, discovery_info.hostname):
            return self.async_abort(reason="already_configured")

        self._discovered_host = host
        self._discovered_name = _discovered_name(discovery_info)
        self.context["title_placeholders"] = {"name": self._discovered_name}
        _LOGGER.debug("Discovered %s at %s", self._discovered_name, host)
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the user to confirm adding a discovered HyperDeck."""
        errors: dict[str, str] = {}
        host = self._discovered_host
        if user_input is not None:
            title, error = await self._async_try_connect(host, DEFAULT_PORT)
            if error is None:
                return self.async_create_entry(
                    title=title,
                    data={CONF_HOST: host, CONF_PORT: DEFAULT_PORT},
                )
            errors["base"] = error

        self._set_confirm_only()
        return self.async_show_form(
            step_id="zeroconf_confirm",
            description_placeholders={"name": self._discovered_name, "host": host},
            errors=errors,
        )
