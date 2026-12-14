"""Ohjattavien laitteiden tilaraportti (rajapinta Hub v5.73).

Integraatio kertoo Varttivahdille, onko jokainen sen ohjaama laite (aikataulun rivit, joiden
rooli ei ole `anturi`: valaistus, puhallin, lattialämmitys, varaaja, rele, vahti ym.) päällä
vai pois. Reitti `/ha/tilat`, runko `{tilat: [{entiteetti, paalla, aika, vahti?, syy?,
komennettu?}]}`, enintään 200 riviä erässä.

- `paalla`: true/false luetusta tilasta, null kun tila on tuntematon (ei saatavilla, unknown,
  entiteetti puuttuu). Ei arvata.
- `aika`: tilan `last_changed` (UTC). Puuttuvalle entiteetille havaintohetki.
- Vahtijäsenellä `vahti` (vahdin id) sekä, jos vahti on tehnyt päätöksen, `syy`
  (`ehto` = lukema rajan yli/alle, `hiljaa` = anturi hiljaa, `kuiva` = vain kirjattu) ja
  `komennettu` (lähettikö integraatio itse viimeisimmän komennon).
- Paikallisesti ohjatulla puhaltimella (0.11, Hub v5.81) aina `syy` (puhallin.SYYT, esim.
  `paalle_raja`, `akuutti_nousu`, `sauna_tauko`) ja `komennettu`, kun päätös on tehty. Hub luopuu
  paikallisesta ohjauksesta, jos entiteetin raportti on yli 15 min vanha: puhallinrivi lähetetään
  vähintään 5 minuutin välein (TILAT_PUHALLIN_VALI) ja heti integraation oman komennon jälkeen.
- Lähetys: muuttunut tila noin minuutin välein, jokainen vähintään 10 minuutin välein, ja
  kerran heti aikataulun haun jälkeen. Kutsuraja kuten lukemissa.

Integraatio vain välittää tilat: tulkinta on Hubissa.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    KUTSURAJA_MIN,
    LUKEMAT_VARA,
    POLKU_TILAT,
    TILAT_ERA,
    TILAT_KAIKKI_VALI,
    TILAT_PUHALLIN_VALI,
    TILAT_VALI,
)
from .coordinator import TunnusVirhe, VarttivahtiVirhe, kutsuja_minuutissa, laheta

_LOGGER = logging.getLogger(__name__)

ROOLI_ANTURI = "anturi"
# Vahdin päätöksen syyt (Hub v5.73). `kasin` ei ole 0.8:ssa käytössä: käsinmuutosta ei
# tunnisteta vahdeille luotettavasti, joten sitä ei arvata.
SYY_EHTO = "ehto"
SYY_HILJAA = "hiljaa"
SYY_KUIVA = "kuiva"

_PAALLE_POIS = ("switch", "light", "fan", "input_boolean")


def paalla(tila: State | None) -> bool | None:
    """Luettu tila: True = päällä, False = pois, None = ei tiedossa (ei arvata).

    switch/light/fan/input_boolean: on/off. climate: `off` → pois, muu tunnettu tila
    (heat, auto, …) → päällä. water_heater: `off` → pois, muu → päällä.
    Muut lajit: on/off, muuten None.
    """
    if tila is None or tila.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return None
    arvo = str(tila.state)
    if tila.domain in ("climate", "water_heater"):
        return arvo != STATE_OFF
    if arvo == STATE_ON:
        return True
    if arvo == STATE_OFF:
        return False
    return None


def raportoitavat(at: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Aikataulun ohjaavat rivit (kaikki paitsi rooli `anturi`), sama entiteetti kerran."""
    if not at:
        return []
    tulos: dict[str, dict[str, Any]] = {}
    for e in at.get("entiteetit") or []:
        eid = e.get("entiteetti")
        if not isinstance(eid, str) or e.get("rooli") == ROOLI_ANTURI or eid in tulos:
            continue
        tulos[eid] = e
    return [tulos[k] for k in sorted(tulos)]


def vahdin_id(e: dict[str, Any]) -> str | None:
    vahti = e.get("vahti")
    if not vahti or vahti.get("id") is None:
        return None
    return str(vahti["id"])


class TilaRaportti:
    """Ohjattavien laitteiden tila Hubiin. Omistaja on PaikallinenOhjaus (tunnus, 401)."""

    def __init__(self, ohjaus) -> None:
        self._ohjaus = ohjaus
        self.hass: HomeAssistant = ohjaus.hass
        self._lukko = asyncio.Lock()
        self._ajastin: Callable[[], None] | None = None
        # entiteetti → (rivi ilman aikaa, aika, lähetysaika)
        self._lahetetyt: dict[str, tuple[dict[str, Any], str, datetime]] = {}
        self._hylkays_kirjattu = False
        self.raportoitu: int | None = None  # viimeisimmän erän rivimäärä
        self.viimeisin_lahetys: datetime | None = None

    def kaynnista(self) -> None:
        if self._ajastin is None:
            self._ajastin = async_track_time_interval(self.hass, self._vali, TILAT_VALI)

    def pysayta(self) -> None:
        if self._ajastin:
            self._ajastin()
            self._ajastin = None

    @callback
    def _vali(self, _nyt: datetime) -> None:
        self._ohjaus._tausta(self.laheta(), "tilat")

    def rivi(self, e: dict[str, Any], nyt: datetime) -> dict[str, Any]:
        eid = e["entiteetti"]
        tila = self.hass.states.get(eid)
        luettu = paalla(tila)
        aika = tila.last_changed if tila is not None else nyt
        rivi: dict[str, Any] = {"entiteetti": eid, "paalla": luettu, "aika": dt_util.as_utc(aika).isoformat()}
        if e.get("puhallin"):
            paatos = self._ohjaus.puhallin_viimeisin.get(eid)
            if paatos and paatos.get("syy"):
                rivi["syy"] = paatos["syy"]
                # Komennettu vain, jos integraation oma viimeisin komento on laitteen nykyinen tila.
                rivi["komennettu"] = bool(paatos.get("komennettu")) and luettu is not None and luettu == paatos.get("tavoite")
            return rivi
        vid = vahdin_id(e)
        if vid is not None:
            rivi["vahti"] = vid
            paatos = self._ohjaus.vahti_viimeisin.get(eid)
            if paatos:
                if paatos["komennettu"] and luettu is not None and luettu != paatos["tavoite"]:
                    # Laitteen tila on muuttunut vahdin komennon jälkeen muuta kautta: syytä ei
                    # tiedetä (ei arvata «kasin»), mutta viimeisin komento ei ollut integraation.
                    rivi["komennettu"] = False
                else:
                    rivi["syy"] = paatos["syy"]
                    rivi["komennettu"] = paatos["komennettu"]
        return rivi

    def valitse(self, nyt: datetime) -> list[dict[str, Any]]:
        """Lähetettävät rivit: muuttuneet ja yli 10 min sitten lähetetyt."""
        rivit: list[dict[str, Any]] = []
        mukana: set[str] = set()
        for e in raportoitavat(self._ohjaus.aikataulu):
            rivi = self.rivi(e, nyt)
            mukana.add(rivi["entiteetti"])
            edellinen = self._lahetetyt.get(rivi["entiteetti"])
            if edellinen is not None:
                ilman_aikaa = {k: v for k, v in rivi.items() if k != "aika"}
                if (
                    edellinen[0] == ilman_aikaa
                    and (edellinen[1] == rivi["aika"] or rivi["paalla"] is None and edellinen[0]["paalla"] is None)
                    and nyt - edellinen[2] < (TILAT_PUHALLIN_VALI if e.get("puhallin") else TILAT_KAIKKI_VALI)
                ):
                    continue
            rivit.append(rivi)
        for eid in list(self._lahetetyt):
            if eid not in mukana:
                del self._lahetetyt[eid]
        return rivit

    async def laheta(self) -> None:
        """Yksi kierros. 5xx/verkko/403 → yritetään seuraavalla kierroksella, 400 → erä
        pudotetaan, 401 → tunnus kumottu (ohjaus loppuu)."""
        if self._lukko.locked():
            return  # edellinen kierros kesken
        kumottu = False
        async with self._lukko:
            ohjaus = self._ohjaus
            if ohjaus.tunnus_kumottu:
                return
            nyt = dt_util.utcnow()
            rivit = self.valitse(nyt)
            for alku in range(0, len(rivit), TILAT_ERA):
                if ohjaus.tunnus_kumottu:
                    break
                if kutsuja_minuutissa(ohjaus.tunnus) >= KUTSURAJA_MIN - LUKEMAT_VARA:
                    _LOGGER.debug("Tilat odottavat: kutsuraja lähellä, loput seuraavalla kierroksella")
                    break
                era = rivit[alku : alku + TILAT_ERA]
                try:
                    vastaus = await laheta(
                        self.hass, ohjaus.palvelin, ohjaus.tunnus, POLKU_TILAT, {"tilat": era}
                    )
                except TunnusVirhe as err:
                    kumottu = err.kumottu
                    if not kumottu:
                        _LOGGER.debug("Tilojen lähetys epäonnistui: %s", err)
                    break
                except VarttivahtiVirhe as err:
                    if err.status == 400:
                        if not self._hylkays_kirjattu:
                            self._hylkays_kirjattu = True
                            _LOGGER.warning(
                                "Varttivahti hylkäsi tilaerän (400, virheellinen runko): %d riviä pudotettiin",
                                len(era),
                            )
                        else:
                            _LOGGER.debug("Tilaerä hylättiin (400): %d riviä pudotettiin", len(era))
                        self._merkitse(era, nyt)
                        continue
                    _LOGGER.debug("Tilojen lähetys epäonnistui (%s); yritetään uudelleen", err)
                    break
                self._merkitse(era, nyt)
                self.raportoitu = len(era)
                self.viimeisin_lahetys = nyt
                raaka = vastaus.get("ohitettu")
                for x in raaka if isinstance(raaka, list) else []:
                    if isinstance(x, dict):
                        _LOGGER.debug("Tila %s ohitettiin (%s)", x.get("entiteetti"), x.get("syy"))
                _LOGGER.debug("Tilat lähetetty: %d", len(era))
                ohjaus._ilmoita()
        if kumottu:
            await self._ohjaus.kumoa_tunnus("tilat")

    def _merkitse(self, era: list[dict[str, Any]], nyt: datetime) -> None:
        for rivi in era:
            self._lahetetyt[rivi["entiteetti"]] = ({k: v for k, v in rivi.items() if k != "aika"}, rivi["aika"], nyt)

    def tyhjenna(self) -> None:
        self._lahetetyt.clear()
