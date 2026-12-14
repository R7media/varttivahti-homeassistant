"""Varttivahti – Home Assistant -integraatio.

Yhteys lähtee Home Assistantista HTTPS:llä Varttivahti-palvelimelle. Kotiverkkoon
ei avata porttia. Integraatio näyttää palvelimen tiedot: hintalogiikka on
palvelimella. Ohjaus: asetuksissa valitun varaajan (water_heater) Koti/Poissa-
komennot (v0.2, varaaja.py) ja Hubin laatiman aikataulun paikallinen suoritus
(v0.3, aikataulu.py), joka jatkuu tallennetulla aikataululla Hubin katkon ajan.
Anturit (v0.4, anturit.py): laite_tunniste, lämpö-/kosteus-/läsnäoloanturit
entiteettilistassa ja liitettyjen anturien lukemat.
Laitteiden tila (v0.8, tilat.py): ohjattavien laitteiden päällä/pois Hubiin, Shelly-kanava.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .aikataulu import PaikallinenOhjaus
from .const import CONF_PALVELIN, CONF_TUNNUS, DOMAIN
from .coordinator import VarttivahtiCoordinator

PLATFORMS = ["sensor", "binary_sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = VarttivahtiCoordinator(hass, entry)
    # Paikallinen ohjaus käynnistyy ennen ensimmäistä kyselyä ja myös silloin, kun Hub
    # ei vastaa: tallennettu aikataulu suoritetaan ilman palvelinta.
    ohjaus = PaikallinenOhjaus(hass, entry, entry.data[CONF_PALVELIN], entry.data[CONF_TUNNUS])
    coordinator.aikataulu = ohjaus
    await ohjaus.async_kaynnista()
    entry.async_on_unload(ohjaus.async_pysayta)
    # Ei async_config_entry_first_refresh: Hubin katko ei saa estää paikallista ohjausta.
    # Anturit näkyvät tällöin «ei saatavilla», tunnusvirhe käynnistää uudelleentunnistuksen.
    await coordinator.async_refresh()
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
