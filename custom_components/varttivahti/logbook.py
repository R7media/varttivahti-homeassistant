"""Lokikirja: Varttivahdin ohjaustoimet laitteen kohdalla (0.10)."""
from __future__ import annotations

from homeassistant.components.logbook import LOGBOOK_ENTRY_ENTITY_ID, LOGBOOK_ENTRY_MESSAGE, LOGBOOK_ENTRY_NAME
from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN
from .diagnostiikka import TAPAHTUMA, kuvaus


@callback
def async_describe_events(hass: HomeAssistant, async_describe_event) -> None:
    @callback
    def kuvaa(event: Event) -> dict[str, str]:
        return {
            LOGBOOK_ENTRY_NAME: "Varttivahti",
            LOGBOOK_ENTRY_MESSAGE: kuvaus(event.data),
            LOGBOOK_ENTRY_ENTITY_ID: event.data.get("entity_id"),
        }

    async_describe_event(DOMAIN, TAPAHTUMA, kuvaa)
