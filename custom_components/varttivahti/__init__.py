"""Varttivahti – Home Assistant -integraatio.

Yhteys lähtee Home Assistantista HTTPS:llä Varttivahti-palvelimelle. Kotiverkkoon
ei avata porttia. Integraatio näyttää palvelimen tiedot: hintalogiikka on
palvelimella. Ohjaus: asetuksissa valitun varaajan (water_heater) Koti/Poissa-
komennot (v0.2, varaaja.py) ja Hubin laatiman aikataulun paikallinen suoritus
(v0.3, aikataulu.py), joka jatkuu tallennetulla aikataululla Hubin katkon ajan.
Anturit (v0.4, anturit.py): laite_tunniste, lämpö-/kosteus-/läsnäoloanturit
entiteettilistassa ja liitettyjen anturien lukemat.
Laitteiden tila (v0.8, tilat.py): ohjattavien laitteiden päällä/pois Hubiin, Shelly-kanava.
Pitkä kysely (v0.9, kuuntelu.py): aikataulun muutokset sekunneissa minuutin sijaan.
Ohjauksen varmistus (v0.10, diagnostiikka.py): ohjausloki Lokikirjaan, «Ohjaus»-anturi.
Puhaltimen paikallinen ohjaus (v0.11, puhallin.py, Hub v5.81): kosteusanturin mukaan HA:ssa.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .aikataulu import PaikallinenOhjaus
from .const import CONF_PALVELIN, CONF_TUNNUS, DOMAIN
from .coordinator import VarttivahtiCoordinator, hae_tila_odottaen
from .kuuntelu import Kuuntelija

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
    # v0.9 (Hub v5.76): pitkä kysely, jotta Sytytä/Sammuta toteutuu sekunneissa.
    palvelin, tunnus = entry.data[CONF_PALVELIN], entry.data[CONF_TUNNUS]
    kuuntelija = Kuuntelija(
        hae=lambda versio: hae_tila_odottaen(hass, palvelin, tunnus, versio),
        tila_data=lambda: coordinator.data,
        versio=lambda: ohjaus.tunnettu_versio,
        muuttui=ohjaus.tila_versio,
        vastasi=coordinator.pitka_kysely_vastasi,
        virhe=coordinator.kirjaa_virhe,
    )
    coordinator.kuuntelija = kuuntelija
    entry.async_on_unload(kuuntelija.pysayta)
    entry.async_create_background_task(hass, kuuntelija.aja(), f"{DOMAIN}_pitka_kysely")
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _paivita(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return ok
