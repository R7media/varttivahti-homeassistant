"""Anturit (rajapinta v5.36/v5.37): laitetunniste, anturien valinta ja lukemat Hubiin.

1) Entiteettilistaan (`/ha/entiteetit`) lisätään valinnainen `laite_tunniste` laiterekisteristä:
   MAC-osoite (`connections`) tai laitteen tunniste (`identifiers`). Sen avulla Varttivahti
   tunnistaa saman laitteen (esim. Shelly) useasta rivistä.
2) Listaan otetaan ohjattavien (climate, light, switch) jälkeen myös anturit, mutta vain
   lämpö- ja kosteusanturit (`sensor`) sekä läsnäolo-/liiketunnistimet (`binary_sensor`).
3) Liitettyjen anturien tila lähetetään `/ha/lukemat`-reitille: muuttuneet noin minuutin
   välein, jokainen vähintään 10 minuutin välein, erissä (enintään 200). Arvo lähetetään
   sellaisenaan (myös `unavailable`/`unknown`); °F-anturia ei muunneta eikä lähetetä.
4) 0.6.0 (Hub v5.56/v5.61): myös teho- (power, W/kW) ja energia-anturit (energy, Wh/kWh/MWh)
   ilmoitetaan, ja jokaisella anturirivillä on `luokka` (device_class) ja `yksikko`. Lukemat
   lähetetään aikataulun `energia_anturit`-listan antureista (HA-laitteiden energia Varttivahtiin).

Integraatio vain välittää lukemat: tulkinta ja laskenta ovat Hubissa.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT, EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    KUTSURAJA_MIN,
    LUKEMAT_ERA,
    LUKEMAT_EI_LIITETTY_TAUKO,
    LUKEMAT_KAIKKI_VALI,
    LUKEMAT_HETI_VALI_S,
    LUKEMAT_HETI_VIIVE_S,
    LUKEMAT_VALI,
    LUKEMAT_VARA,
    POLKU_LUKEMAT,
)
from .coordinator import TunnusVirhe, VarttivahtiVirhe, kutsuja_minuutissa, laheta

_LOGGER = logging.getLogger(__name__)

# Raportoitavat anturit lajeittain: vain nämä device_classit.
ANTURILUOKAT: dict[str, tuple[str, ...]] = {
    "sensor": ("temperature", "humidity", "power", "energy"),
    "binary_sensor": ("occupancy", "motion", "presence"),
}
ANTURIT = tuple(ANTURILUOKAT)
ROOLI_ANTURI = "anturi"

# Hub v5.36: laite_tunniste /^[A-Za-z0-9:._-]{1,64}$/
_SALLIMATON = re.compile(r"[^A-Za-z0-9:._-]")
TUNNISTE_MAX = 64

# Hyväksytyt yksiköt. °F-anturia ei muunneta: se jätetään lähettämättä.
YKSIKOT = ("°C", "%", "W", "kW", "Wh", "kWh", "MWh")
# Antureiden järjestys listassa (300 rajan sisällä): huoneanturit ennen teho- ja energia-antureita.
LUOKKA_JARJESTYS = {"temperature": 0, "humidity": 0, "occupancy": 1, "motion": 1, "presence": 1, "power": 2, "energy": 3}
FAHRENHEIT = "°F"

# Hubin ohitussyyt, joiden jälkeen lukema pudotetaan (ei uudelleenlähetystä).
PUDOTA_SYYT = ("aika", "tulevaisuudessa", "vanha", "arvo", "ennallaan", "ei_saatavilla")
SYY_EI_LIITETTY = "ei_liitetty"


# --- Laitetunniste ---


def siisti_tunniste(arvo: Any) -> str | None:
    """Arvo Hubin muotoon: kielletyt merkit → `_`, enintään 64 merkkiä. Tyhjä → None."""
    if arvo is None or isinstance(arvo, bool):
        return None
    teksti = _SALLIMATON.sub("_", str(arvo).strip())[:TUNNISTE_MAX]
    return teksti if teksti.strip("_") else None


def laite_tunniste(laite: dr.DeviceEntry | None, alusta: str | None = None) -> str | None:
    """Laitteen MAC (`connections`, ("mac", …)) tai muuten tunniste (`identifiers`).

    Tunnisteista suositaan entiteetin oman alustan tunnistetta (esim. ("shelly", …)),
    muuten valitaan järjestyksessä ensimmäinen, jotta tulos pysyy samana kerrasta toiseen.
    """
    if laite is None:
        return None
    for laji, arvo in sorted(laite.connections or (), key=lambda x: tuple(map(str, x))):
        if laji == dr.CONNECTION_NETWORK_MAC:
            tunniste = siisti_tunniste(arvo)
            if tunniste:
                return tunniste
    tunnisteet = sorted(
        (x for x in laite.identifiers or () if isinstance(x, tuple) and len(x) >= 2),
        key=lambda x: (x[0] != alusta, tuple(map(str, x))),
    )
    for tunniste in tunnisteet:
        siisti = siisti_tunniste(tunniste[1])
        if siisti:
            return siisti
    return None


# --- Kanavavihje (Hub v5.60) ---

# Shelly-integraation unique_id:n loppu: Gen2+ (RPC) `<mac>-switch:1` / `<mac>-light:0`,
# Gen1 (block) `<mac>-relay_1` / `<mac>-light_0`. Muuta muotoa ei tulkita (ei arvata).
_SHELLY_KANAVA = re.compile(r"[-_](?:switch:(\d+)|light:(\d+)|relay_(\d+)|light_(\d+))$")
KANAVA_MAX = 7
SHELLY_ALUSTA = "shelly"


def shelly_kanava(verkkotunnus: str, merkinta: er.RegistryEntry | None) -> int | None:
    """Monikanavaisen Shellyn lähdön numero (0–7) switch-/light-entiteetille, muuten None."""
    if verkkotunnus not in ("switch", "light") or merkinta is None or merkinta.platform != SHELLY_ALUSTA:
        return None
    uid = merkinta.unique_id
    if not isinstance(uid, str):
        return None
    osuma = _SHELLY_KANAVA.search(uid)
    if not osuma:
        return None
    kanava = int(next(x for x in osuma.groups() if x is not None))
    return kanava if 0 <= kanava <= KANAVA_MAX else None


# --- Anturien valinta ---


def laiteluokka(tila: State, merkinta: er.RegistryEntry | None) -> str | None:
    """device_class tilan attribuutista tai entiteettirekisteristä (käyttäjän valinta ensin)."""
    luokka = tila.attributes.get(ATTR_DEVICE_CLASS)
    if not luokka and merkinta is not None:
        luokka = merkinta.device_class or merkinta.original_device_class
    return luokka if isinstance(luokka, str) and luokka else None


def on_anturi(tila: State, merkinta: er.RegistryEntry | None) -> bool:
    """Raportoitava anturi: sensor lämpö/kosteus, binary_sensor läsnäolo/liike."""
    luokat = ANTURILUOKAT.get(tila.domain)
    return bool(luokat) and laiteluokka(tila, merkinta) in luokat


def liitetyt_anturit(data: Any) -> list[str] | None:
    """Aikataulun (`/ha/aikataulu`) anturirivit: rooli `anturi` → liitetty.

    None = tuntematon (aikataulussa ei ole yhtään sensor-/binary_sensor-riviä), jolloin
    lukemat lähetetään kaikista ilmoitetuista antureista ja Hubin `ei_liitetty` opettaa.
    """
    if not isinstance(data, dict):
        return None
    # Hub v5.61: liitetyt teho- ja energia-anturit (toimii myös ilman Optimia).
    energia_lista = data.get("energia_anturit")
    energia = sorted({
        x for x in energia_lista if isinstance(x, str) and x.startswith("sensor.")
    }) if isinstance(energia_lista, list) else []
    if not isinstance(data.get("entiteetit"), list):
        return energia if isinstance(energia_lista, list) else None
    # Hub v5.37: ilman Optimia entiteetit on tyhjä, eikä anturiliitoksia ole → vain energia-anturit.
    # Hub v5.71: lisäpaketin tukirooli «anturi» (esim. vahdin anturi) avaa anturirivit ilman Optimia.
    pr = data.get("paketti_roolit")
    if data.get("optimi") is False and not (isinstance(pr, list) and ROOLI_ANTURI in pr):
        return energia
    anturirivit = [
        r for r in data["entiteetit"]
        if isinstance(r, dict) and isinstance(r.get("entiteetti"), str)
        and r["entiteetti"].split(".", 1)[0] in ANTURIT and "." in r["entiteetti"]
    ]
    if not anturirivit:
        return energia if isinstance(energia_lista, list) else None
    return sorted({r["entiteetti"] for r in anturirivit if r.get("rooli") == ROOLI_ANTURI} | set(energia))


def lukema(tila: State | None) -> dict[str, Any] | None:
    """Yksi lukema {entiteetti, arvo, yksikko?, aika}. None = ei lähetetä (°F, outo yksikkö)."""
    if tila is None:
        return None
    yksikko = tila.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    rivi: dict[str, Any] = {"entiteetti": tila.entity_id, "arvo": str(tila.state)}
    if tila.domain == "sensor" and yksikko not in (None, ""):
        if yksikko not in YKSIKOT:
            return None  # °F tai muu: ei muunneta eikä arvata
        rivi["yksikko"] = yksikko
    aika = getattr(tila, "last_reported", None) or tila.last_updated
    rivi["aika"] = dt_util.as_utc(aika).isoformat()
    return rivi


# --- Lukemien lähetys ---


@callback
def _anturin_arvo_muuttui(data: Any) -> bool:
    """Tapahtumasuodatin: sensor-entiteetin arvo (ei pelkkä attribuutti) muuttui."""
    eid = data.get("entity_id")
    if not isinstance(eid, str) or not eid.startswith("sensor."):
        return False
    uusi, vanha = data.get("new_state"), data.get("old_state")
    return uusi is not None and vanha is not None and uusi.state != vanha.state


class AnturiLukemat:
    """Liitettyjen anturien lukemat Hubiin. Omistaja on PaikallinenOhjaus (tunnus, 401)."""

    def __init__(self, ohjaus) -> None:
        self._ohjaus = ohjaus
        self.hass: HomeAssistant = ohjaus.hass
        self._lukko = asyncio.Lock()
        self._ajastin: Callable[[], None] | None = None
        # entiteetti → (arvo, yksikko, lähetysaika)
        self._lahetetyt: dict[str, tuple[str, str | None, datetime]] = {}
        self._tauko: dict[str, datetime] = {}  # ei_liitetty → ei lähetetä ennen tätä
        self._ohitetut_yksikot: set[str] = set()
        self.viimeisin_lahetys: datetime | None = None
        self._kuuntelu: Callable[[], None] | None = None
        self._heti: Callable[[], None] | None = None
        self._heti_viimeksi: float = 0.0

    def kaynnista(self) -> None:
        if self._ajastin is None:
            self._ajastin = async_track_time_interval(self.hass, self._vali, LUKEMAT_VALI)
        if self._kuuntelu is None:
            # 0.9.2: liitetyn anturin muutos heti (ei minuutin odotusta).
            self._kuuntelu = self.hass.bus.async_listen(
                EVENT_STATE_CHANGED, self._muuttui, event_filter=_anturin_arvo_muuttui
            )

    def pysayta(self) -> None:
        if self._ajastin:
            self._ajastin()
            self._ajastin = None
        if self._kuuntelu:
            self._kuuntelu()
            self._kuuntelu = None
        if self._heti:
            self._heti()
            self._heti = None

    @callback
    def _muuttui(self, event: Event) -> None:
        """Liitetyn anturin arvo muuttui: lähetys koostetaan pienellä viiveellä ja rajataan väliin."""
        if self._heti is not None or event.data.get("entity_id") not in set(self.kohteet(dt_util.utcnow())):
            return
        odota = max(LUKEMAT_HETI_VIIVE_S, LUKEMAT_HETI_VALI_S - (self.hass.loop.time() - self._heti_viimeksi))
        self._heti = async_call_later(self.hass, odota, self._heti_laukesi)

    @callback
    def _heti_laukesi(self, _nyt: datetime) -> None:
        self._heti = None
        self._heti_viimeksi = self.hass.loop.time()
        self._ohjaus._tausta(self.laheta(), "lukemat_heti")

    @callback
    def _vali(self, _nyt: datetime) -> None:
        self._ohjaus._tausta(self.laheta(), "lukemat")

    def kohteet(self, nyt: datetime) -> list[str]:
        """Anturit, joiden lukemat lähetetään: liitetyt (aikataulusta) tai, jos niitä ei
        tiedetä, kaikki Hubille ilmoitetut anturit. Tauolla olevat (`ei_liitetty`) pois."""
        liitetyt = self._ohjaus.liitetyt_anturit
        if liitetyt is None:
            liitetyt = self._ohjaus.ilmoitetut_anturit
        for eid, asti in list(self._tauko.items()):
            if asti <= nyt:
                del self._tauko[eid]
        return [eid for eid in liitetyt if eid not in self._tauko]

    def valitse(self, nyt: datetime) -> list[dict[str, Any]]:
        """Lähetettävät lukemat: muuttuneet ja yli 10 min sitten lähetetyt."""
        rivit: list[dict[str, Any]] = []
        for eid in self.kohteet(nyt):
            tila = self.hass.states.get(eid)
            rivi = lukema(tila)
            if rivi is None:
                if tila is not None and eid not in self._ohitetut_yksikot:
                    self._ohitetut_yksikot.add(eid)
                    _LOGGER.info(
                        "Anturi %s: yksikkö %s ei ole °C tai %%; lukemia ei lähetetä (ei muunneta)",
                        eid, tila.attributes.get(ATTR_UNIT_OF_MEASUREMENT),
                    )
                continue
            self._ohitetut_yksikot.discard(eid)
            edellinen = self._lahetetyt.get(eid)
            if (
                edellinen is not None
                and edellinen[:2] == (rivi["arvo"], rivi.get("yksikko"))
                and nyt - edellinen[2] < LUKEMAT_KAIKKI_VALI
            ):
                continue
            rivit.append(rivi)
        return rivit

    async def laheta(self) -> None:
        """Yksi kierros. 5xx/verkko → yritetään seuraavalla kierroksella, 400 → erä pudotetaan,
        401 → tunnus kumottu (ohjaus loppuu), 403 → kierros keskeytetään."""
        if self._lukko.locked():
            return  # edellinen kierros kesken
        kumottu = False
        async with self._lukko:
            ohjaus = self._ohjaus
            if ohjaus.tunnus_kumottu:
                return
            nyt = dt_util.utcnow()
            rivit = self.valitse(nyt)
            for alku in range(0, len(rivit), LUKEMAT_ERA):
                if ohjaus.tunnus_kumottu:
                    break
                if kutsuja_minuutissa(ohjaus.tunnus) >= KUTSURAJA_MIN - LUKEMAT_VARA:
                    _LOGGER.debug("Lukemat odottavat: kutsuraja lähellä, loput seuraavalla kierroksella")
                    break
                era = rivit[alku : alku + LUKEMAT_ERA]
                try:
                    vastaus = await laheta(
                        self.hass, ohjaus.palvelin, ohjaus.tunnus, POLKU_LUKEMAT, {"lukemat": era}
                    )
                except TunnusVirhe as err:
                    kumottu = err.kumottu
                    if not kumottu:
                        _LOGGER.debug("Lukemien lähetys epäonnistui: %s", err)
                    break
                except VarttivahtiVirhe as err:
                    if err.status == 400:
                        _LOGGER.warning(
                            "Varttivahti hylkäsi lukemaerän (400, virheellinen runko): %d lukemaa pudotettiin",
                            len(era),
                        )
                        self._merkitse(era, nyt)
                        continue
                    _LOGGER.debug("Lukemien lähetys epäonnistui (%s); yritetään uudelleen", err)
                    break
                self._kasittele_vastaus(era, vastaus, nyt)
        if kumottu:
            await self._ohjaus.kumoa_tunnus("lukemat")

    def _merkitse(self, era: list[dict[str, Any]], nyt: datetime) -> None:
        for rivi in era:
            self._lahetetyt[rivi["entiteetti"]] = (rivi["arvo"], rivi.get("yksikko"), nyt)

    def _kasittele_vastaus(self, era: list[dict[str, Any]], vastaus: dict[str, Any], nyt: datetime) -> None:
        """{ok, tallennettu, ohitettu: [{entiteetti, syy}]}. ei_liitetty → tauko 1 h;
        muut syyt → lukema pudotetaan (debug)."""
        self.viimeisin_lahetys = nyt
        ohitetut: dict[str, str] = {}
        raaka = vastaus.get("ohitettu")
        for x in raaka if isinstance(raaka, list) else []:
            if isinstance(x, dict) and isinstance(x.get("entiteetti"), str):
                ohitetut[x["entiteetti"]] = str(x.get("syy"))
        tauolle = []
        for rivi in era:
            eid = rivi["entiteetti"]
            syy = ohitetut.get(eid)
            if syy == SYY_EI_LIITETTY:
                self._tauko[eid] = nyt + LUKEMAT_EI_LIITETTY_TAUKO
                self._lahetetyt.pop(eid, None)
                tauolle.append(eid)
                continue
            if syy is not None:
                _LOGGER.debug(
                    "Lukema %s ohitettiin (%s)%s", eid, syy,
                    "" if syy in PUDOTA_SYYT else " – tuntematon syy, pudotetaan",
                )
            self._lahetetyt[eid] = (rivi["arvo"], rivi.get("yksikko"), nyt)
        if tauolle:
            _LOGGER.debug("Ei liitetty Varttivahdissa, tauko 1 h: %s", ", ".join(tauolle))
        _LOGGER.debug(
            "Lukemat lähetetty: %d, tallennettu %s, ohitettu %d",
            len(era), vastaus.get("tallennettu"), len(ohitetut),
        )

    def tyhjenna(self) -> None:
        self._lahetetyt.clear()
        self._tauko.clear()

