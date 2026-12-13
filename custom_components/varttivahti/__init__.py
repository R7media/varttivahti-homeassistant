"""Varttivahti – Home Assistant -integraatio.

Yhteys lähtee Home Assistantista HTTPS:llä Varttivahti-palvelimelle. Kotiverkkoon
ei avata porttia. Integraatio näyttää palvelimen tiedot: hintalogiikka on
palvelimella. Ainoa ohjaus (v0.2): asetuksissa valitun varaajan (water_heater)
Koti/Poissa-komennot, ks. varaaja.py. Muuta ohjausta ei ole kytketty.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import VarttivahtiCoordinator

PLATFORMS = ["sensor", "binary_sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = VarttivahtiCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_paivita))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _paivita(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return ok
