"""Midea-varaajan (water_heater) Koti/Poissa-komennot (rajapinta v5.26).

Varttivahti ei koskaan yhdistä kotiverkkoon: integraatio hakee komennot
`/ha/tila`-kyselyn `komennot`-kentästä, suorittaa ne valitulle water_heater-
entiteetille ja kuittaa. Kuittaukseen luetaan varaajan tila uudelleen Home
Assistantista komennon jälkeen; pyydettyä arvoa ei koskaan kopioida.

Säännöt:
- Tuntematon `laji` ohitetaan. Vanhentunutta komentoa (nyt > voimassa_asti) ei suoriteta.
- Ilman valittua entiteettiä komentoa ei suoriteta: kuittaus `ok: false` ilman `varaaja`-kenttää.
- Pyydettyä tavoitetta ei muuteta (vain yksikkö muunnetaan, jos HA käyttää °F).
- Puuttuva lämpötila on None, ei nolla.
"""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    ATTR_TEMPERATURE,
    STATE_OFF,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

_LOGGER = logging.getLogger(__name__)

VESI = "water_heater"
LAJI_VARAAJA = "varaaja"
TOIMET = ("pois", "lammita", "palauta")

# water_heater-entiteetin ominaisuudet (WaterHeaterEntityFeature) ja attribuutit.
OMINAISUUS_TAVOITE = 1
OMINAISUUS_TILA = 2
OMINAISUUS_PAALLE_POIS = 8
ATTR_NYKYLAMPO = "current_temperature"
ATTR_TOIMINTATILA = "operation_mode"
ATTR_TILALISTA = "operation_list"

# Aula vahvistaa tavoitteen ±0,5 °C:n tarkkuudella; odotetaan saman verran.
TOLERANSSI_C = 0.5
# Kuinka kauan odotetaan, että laite raportoi uuden tilan ennen kuittausta.
ODOTUS_S = 15.0
ODOTUS_VALI_S = 1.0

# Palvelin hylkää lukeman (400), jos arvo on näiden ulkopuolella: silloin arvo on None.
TAVOITE_RAJAT = (0.0, 100.0)
LAMPO_RAJAT = (-20.0, 120.0)


class VaraajaVirhe(Exception):
    """Komentoa ei voi suorittaa tällä entiteetillä."""


def _luku(arvo: Any) -> float | None:
    if isinstance(arvo, bool) or not isinstance(arvo, (int, float)):
        return None
    arvo = float(arvo)
    return arvo if math.isfinite(arvo) else None


def _yksikko(hass: HomeAssistant) -> str:
    return hass.config.units.temperature_unit


def celsiuksiksi(hass: HomeAssistant, arvo: Any) -> float | None:
    """HA:n attribuutti (järjestelmän yksikkö) → °C. Puuttuva → None."""
    luku = _luku(arvo)
    if luku is None:
        return None
    yksikko = _yksikko(hass)
    if yksikko == UnitOfTemperature.CELSIUS:
        return luku
    return TemperatureConverter.convert(luku, yksikko, UnitOfTemperature.CELSIUS)


def jarjestelman_yksikkoon(hass: HomeAssistant, celsius: float) -> float:
    """°C → HA:n järjestelmän yksikkö (set_temperature ottaa sen). Arvo ei muutu."""
    yksikko = _yksikko(hass)
    if yksikko == UnitOfTemperature.CELSIUS:
        return celsius
    return TemperatureConverter.convert(celsius, UnitOfTemperature.CELSIUS, yksikko)


def _rajattu(arvo: float | None, rajat: tuple[float, float]) -> float | None:
    if arvo is None or not rajat[0] <= arvo <= rajat[1]:
        return None
    return arvo


def lue_tila(hass: HomeAssistant, entity_id: str) -> dict[str, Any] | None:
    """Varaajan nykytila HA:n tilakoneesta: {paalla, tavoite_c, lampotila_c}.

    None, jos entiteettiä ei ole tai sen tila on tuntematon / ei saatavilla.
    """
    tila = hass.states.get(entity_id)
    if tila is None or tila.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return None
    return {
        "paalla": tila.state != STATE_OFF,
        "tavoite_c": _rajattu(celsiuksiksi(hass, tila.attributes.get(ATTR_TEMPERATURE)), TAVOITE_RAJAT),
        "lampotila_c": _rajattu(celsiuksiksi(hass, tila.attributes.get(ATTR_NYKYLAMPO)), LAMPO_RAJAT),
    }


def _vastaa(luettu: dict[str, Any] | None, paalla: bool, tavoite_c: float | None) -> bool:
    """Sama ehto kuin Aulan vahvistuksessa."""
    if luettu is None or luettu["paalla"] is not paalla:
        return False
    if paalla and tavoite_c is not None:
        return luettu["tavoite_c"] is not None and abs(luettu["tavoite_c"] - tavoite_c) <= TOLERANSSI_C
    return True


def muista_toimintatila(hass: HomeAssistant, entity_id: str, muisti: dict[str, str]) -> None:
    """Muista viimeisin päällä-tilan toimintatila (esim. Poissa-jakson jälkeistä paluuta varten)."""
    tila = hass.states.get(entity_id)
    if tila is None:
        return
    tt = tila.attributes.get(ATTR_TOIMINTATILA)
    if isinstance(tt, str) and tt not in (STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN):
        muisti[entity_id] = tt


class _Entiteetti:
    """Entiteetin ominaisuudet palveluvalintaa varten."""

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        tila = hass.states.get(entity_id)
        if tila is None or tila.state == STATE_UNAVAILABLE:
            raise VaraajaVirhe("entiteetti ei ole saatavilla")
        self.tila = tila.state
        attr = tila.attributes
        ominaisuudet = attr.get(ATTR_SUPPORTED_FEATURES)
        self.ominaisuudet = ominaisuudet if isinstance(ominaisuudet, int) else 0
        lista = attr.get(ATTR_TILALISTA)
        self.tilat = [t for t in lista if isinstance(t, str)] if isinstance(lista, list) else []
        tt = attr.get(ATTR_TOIMINTATILA)
        self.toimintatila = tt if isinstance(tt, str) else None

    def tukee(self, ominaisuus: int) -> bool:
        return bool(self.ominaisuudet & ominaisuus)

    @property
    def tilavaihto(self) -> bool:
        return self.tukee(OMINAISUUS_TILA) and bool(self.tilat)

    def paalla_tila(self, muistettu: str | None) -> str | None:
        """Ei-off-toimintatila päälle kytkemiseen: nykyinen, muistettu, muuten listan ensimmäinen."""
        for ehdokas in (self.toimintatila, muistettu):
            if ehdokas and ehdokas != STATE_OFF and ehdokas in self.tilat:
                return ehdokas
        return next((t for t in self.tilat if t != STATE_OFF), None)


async def _kutsu(hass: HomeAssistant, palvelu: str, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(
        VESI, palvelu, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


async def _aseta_paalla(
    hass: HomeAssistant, entity_id: str, paalla: bool, muisti: dict[str, str]
) -> None:
    e = _Entiteetti(hass, entity_id)
    if e.tukee(OMINAISUUS_PAALLE_POIS):
        await _kutsu(hass, "turn_on" if paalla else "turn_off", entity_id)
        return
    if e.tilavaihto:
        if not paalla:
            if STATE_OFF not in e.tilat:
                raise VaraajaVirhe("entiteetillä ei ole off-toimintatilaa")
            await _kutsu(hass, "set_operation_mode", entity_id, operation_mode=STATE_OFF)
            return
        if e.tila != STATE_OFF and e.toimintatila not in (None, STATE_OFF):
            return  # jo päällä: käyttäjän toimintatila säilyy
        tila = e.paalla_tila(muisti.get(entity_id))
        if tila is None:
            raise VaraajaVirhe("entiteetillä ei ole päällä-toimintatilaa")
        await _kutsu(hass, "set_operation_mode", entity_id, operation_mode=tila)
        return
    if (e.tila != STATE_OFF) is paalla:
        return  # jo pyydetyssä tilassa, kytkentää ei tarvita
    raise VaraajaVirhe("entiteetti ei tue päälle/pois-kytkentää eikä toimintatilaa")


async def _aseta_tavoite(hass: HomeAssistant, entity_id: str, tavoite_c: float) -> None:
    e = _Entiteetti(hass, entity_id)
    if not e.tukee(OMINAISUUS_TAVOITE):
        raise VaraajaVirhe("entiteetti ei tue tavoitelämpötilaa")
    await _kutsu(
        hass, "set_temperature", entity_id, temperature=jarjestelman_yksikkoon(hass, tavoite_c)
    )


async def suorita(
    hass: HomeAssistant, entity_id: str, komento: dict[str, Any], muisti: dict[str, str]
) -> None:
    """Suorita yksi tarkistettu komento. Virhe nousee kutsujalle (→ ok: false)."""
    toimi = komento["toimi"]
    tavoite = komento["tavoite_c"]
    if toimi == "pois":
        await _aseta_paalla(hass, entity_id, False, muisti)
        return
    if toimi == "lammita":
        await _aseta_paalla(hass, entity_id, True, muisti)
        if tavoite is not None:
            await _aseta_tavoite(hass, entity_id, tavoite)
        return
    # palauta: käyttäjän alkuperäinen asetus; tavoite None = älä koske tavoitteeseen.
    if komento["paalla"]:
        await _aseta_paalla(hass, entity_id, True, muisti)
        if tavoite is not None:
            await _aseta_tavoite(hass, entity_id, tavoite)
    else:
        if tavoite is not None:
            await _aseta_tavoite(hass, entity_id, tavoite)  # ennen sammutusta: osa laitteista ei ota asetusta pois päältä
        await _aseta_paalla(hass, entity_id, False, muisti)


def tarkista(komento: Any, nyt: datetime) -> tuple[dict[str, Any] | None, str | None]:
    """Palauttaa (komento, syy). Komento None = ei käsitellä lainkaan; syy kertoo miksi.

    Kentät: id, laji, toimi, paalla, tavoite_c, voimassa_asti.
    """
    if not isinstance(komento, dict) or komento.get("laji") != LAJI_VARAAJA:
        return None, "tuntematon_laji"
    kid = komento.get("id")
    if not isinstance(kid, str) or not kid:
        return None, "ei_tunnistetta"
    asti = komento.get("voimassa_asti")
    asti_aika = dt_util.parse_datetime(asti) if isinstance(asti, str) else None
    if asti_aika is None or nyt > asti_aika:
        return None, "vanhentunut"
    toimi = komento.get("toimi")
    paalla = komento.get("paalla")
    tavoite_raaka = komento.get("tavoite_c")
    tavoite = _luku(tavoite_raaka)
    if (
        toimi not in TOIMET
        or not isinstance(paalla, bool)
        or (tavoite_raaka is not None and tavoite is None)
    ):
        return {"id": kid, "virheellinen": True}, "virheellinen"
    return {"id": kid, "toimi": toimi, "paalla": paalla, "tavoite_c": tavoite}, None


async def odota_tila(
    hass: HomeAssistant,
    entity_id: str,
    paalla: bool,
    tavoite_c: float | None,
    aikaraja_s: float = ODOTUS_S,
) -> dict[str, Any] | None:
    """Odota, että laite raportoi pyydetyn tilan, ja palauta LUETTU tila.

    Laitteet päivittävät tilansa usein vasta hetken päästä palvelukutsusta. Jos tila ei
    täsmää aikarajassa, palautetaan viimeisin luettu tila sellaisenaan (Aula ei vahvista).
    """
    odotettu = 0.0
    while True:
        luettu = lue_tila(hass, entity_id)
        if _vastaa(luettu, paalla, tavoite_c) or odotettu >= aikaraja_s:
            return luettu
        await asyncio.sleep(ODOTUS_VALI_S)
        odotettu += ODOTUS_VALI_S


def _pyydetty(komento: dict[str, Any]) -> tuple[bool, float | None]:
    if komento["toimi"] == "pois":
        return False, None
    if komento["toimi"] == "lammita":
        return True, komento["tavoite_c"]
    return komento["paalla"], komento["tavoite_c"]


Kuittaaja = Callable[[dict[str, Any]], Awaitable[None]]


async def kasittele_komennot(
    hass: HomeAssistant,
    entity_id: str | None,
    komennot: Any,
    kuittaa: Kuittaaja,
    muisti: dict[str, str],
    nyt: datetime | None = None,
    aikaraja_s: float = ODOTUS_S,
    este: Callable[[], str | None] | None = None,
    rajat: Callable[[], dict[str, Any] | None] | None = None,
) -> None:
    """Käy komennot läpi järjestyksessä ja kuittaa jokaisen käsitellyn.

    0.11.1 (🔴 katselmointi 14.12.2026): varaajakomennot ohittivat hätäkatkaisimen, kuiva-ajon ja paikalliset rajat.
    `este()` palauttaa syyn, jos komentoja ei saa suorittaa (hätäkatkaisin, kuiva-ajo, ei aikataulua) → ei suoriteta,
    kuitataan ok false ja syy. `rajat()` antaa varaajan paikalliset rajat { min, max } (°C): tavoite rajojen ulkopuolella →
    ei suoriteta (ei pyöristetä hiljaa toiseksi arvoksi). Puuttuva `este` = ei suoriteta (turvallinen suunta).
    """
    if not isinstance(komennot, list) or not komennot:
        return
    for raaka in komennot:
        komento, syy = tarkista(raaka, nyt or dt_util.utcnow())
        if komento is None:
            if syy == "vanhentunut":
                _LOGGER.info("Varaajakomento ohitettu: vanhentunut (%s)", raaka.get("id"))
            elif syy != "tuntematon_laji":
                _LOGGER.warning("Varaajakomento ohitettu: %s", syy)
            continue
        kid = komento["id"]
        if not entity_id:
            _LOGGER.info(
                "Varaajakomento %s jätetään suorittamatta: varaajan entiteettiä ei ole valittu "
                "integraation asetuksissa",
                kid,
            )
            await kuittaa({"id": kid, "ok": False})
            continue
        if komento.get("virheellinen"):
            _LOGGER.warning("Varaajakomento %s on virheellinen, ei suoriteta", kid)
            await kuittaa(_kuittaus(kid, False, lue_tila(hass, entity_id)))
            continue
        syy_este = este() if este is not None else "ei_tarkistusta"
        if syy_este:
            _LOGGER.warning("Varaajakomento %s jätetään suorittamatta: %s", kid, syy_este)
            k = _kuittaus(kid, False, lue_tila(hass, entity_id))
            k["syy"] = syy_este
            await kuittaa(k)
            continue
        r = rajat() if rajat is not None else None
        tav = komento.get("tavoite_c")
        if r and isinstance(tav, (int, float)) and (
            (isinstance(r.get("min"), (int, float)) and tav < r["min"]) or (isinstance(r.get("max"), (int, float)) and tav > r["max"])
        ):
            _LOGGER.warning("Varaajakomento %s: tavoite %s °C on paikallisten rajojen %s ulkopuolella, ei suoriteta", kid, tav, r)
            k = _kuittaus(kid, False, lue_tila(hass, entity_id))
            k["syy"] = "raja"
            await kuittaa(k)
            continue

        _LOGGER.info(
            "Varaajakomento %s: %s (päällä %s, tavoite %s °C) → %s",
            kid, komento["toimi"], komento["paalla"], komento["tavoite_c"], entity_id,
        )
        muista_toimintatila(hass, entity_id, muisti)
        ok = True
        try:
            await suorita(hass, entity_id, komento, muisti)
        except Exception as err:  # noqa: BLE001 – mikä tahansa palveluvirhe = ok: false
            ok = False
            _LOGGER.warning("Varaajakomento %s epäonnistui: %s", kid, err)
        if ok:
            paalla, tavoite = _pyydetty(komento)
            luettu = await odota_tila(hass, entity_id, paalla, tavoite, aikaraja_s)
        else:
            luettu = lue_tila(hass, entity_id)
        _LOGGER.info("Varaajakomento %s suoritettu: ok %s, tila jälkeen %s", kid, ok, luettu)
        await kuittaa(_kuittaus(kid, ok, luettu))


def _kuittaus(kid: str, ok: bool, luettu: dict[str, Any] | None) -> dict[str, Any]:
    kuittaus: dict[str, Any] = {"id": kid, "ok": ok}
    if luettu is not None:
        kuittaus["varaaja"] = luettu  # luettu tila, ei pyydetty
    return kuittaus
