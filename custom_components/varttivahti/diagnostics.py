"""Lataa diagnostiikka (Asetukset → Laitteet ja palvelut → Varttivahti → ⋮ → Lataa diagnostiikka).
Siltatunnus ja palvelimen osoite peitetään. 0.10."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_PALVELIN, CONF_TUNNUS, DOMAIN

PEITETTAVAT = {CONF_TUNNUS, CONF_PALVELIN, "tunnus", "token"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry) -> dict[str, Any]:
    c = hass.data[DOMAIN][entry.entry_id]
    o = c.aikataulu
    k = getattr(c, "kuuntelija", None)
    return async_redact_data(
        {
            "versio": entry.version,
            "asetukset": dict(entry.data),
            "yhteys": c.yhteys_tila(),
            "pitka_kysely": {"kyselyja": k.kyselyja, "muutoksia": k.muutoksia, "kaynnissa": k.kaynnissa} if k else None,
            "aikataulu_attribuutit": o.attribuutit() if o else None,
            "aikataulu": o.aikataulu if o else None,
            "laitteet": o.laitteet() if o else None,
            "historia": list(o.loki.historia) if o else [],
            "tila_kysely": c.data,
        },
        PEITETTAVAT,
    )
