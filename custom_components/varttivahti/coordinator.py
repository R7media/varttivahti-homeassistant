"""Hakee Varttivahdin tilan palvelimelta. Hintalogiikka on vain palvelimella."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_PALVELIN,
    CONF_TUNNUS,
    CONF_VARAAJA,
    DOMAIN,
    KUTSURAJA_MIN,
    KYSELY_AIKARAJA_S,
    OTSAKE_TUNNUS,
    PAIVITYSVALI,
    PITKA_KYSELY_AIKARAJA_S,
    PITKA_KYSELY_MAX_S,
    POLKU_KUITTAUS,
    POLKU_LUKEMA,
    POLKU_TILA,
    RAJAPINTA_VERSIO,
    TIETO_VANHENEE,
)
from .varaaja import kasittele_komennot, lue_tila, muista_toimintatila

_LOGGER = logging.getLogger(__name__)


class VarttivahtiVirhe(Exception):
    """Palvelimen vastaus ei kelpaa. `status` = HTTP-tila, None verkkovirheessä."""

    def __init__(self, viesti: str, status: int | None = None) -> None:
        super().__init__(viesti)
        self.status = status


class TunnusVirhe(VarttivahtiVirhe):
    """Siltatunnus on virheellinen (403) tai kumottu (401)."""

    @property
    def kumottu(self) -> bool:
        """Hub v5.34: 401 mistä tahansa kutsusta = tunnus kumottu."""
        return self.status == 401


# Hubin raja on 20 kutsua minuutissa siltatunnusta kohden kaikille reiteille yhteensä.
# Kirjanpito tunnuksen mukaan (tunnusta ei kirjata lokiin); matalan prioriteetin
# lähetykset (anturilukemat) väistävät, kun raja lähestyy.
_KUTSUT: dict[str, deque[float]] = {}


def _kirjaa_kutsu(tunnus: str) -> None:
    jono = _KUTSUT.setdefault(tunnus, deque(maxlen=KUTSURAJA_MIN * 2))
    jono.append(time.monotonic())


def kutsuja_minuutissa(tunnus: str) -> int:
    """Hubiin tehdyt kutsut tällä tunnuksella viimeisen 60 sekunnin aikana."""
    jono = _KUTSUT.get(tunnus)
    if not jono:
        return 0
    raja = time.monotonic() - 60.0
    while jono and jono[0] < raja:
        jono.popleft()
    return len(jono)


async def hae_tila(hass: HomeAssistant, palvelin: str, tunnus: str) -> dict[str, Any]:
    """Hae tila. Tunnusta ei kirjata lokiin."""
    return await hae(hass, palvelin, tunnus, POLKU_TILA)


async def hae_tila_odottaen(
    hass: HomeAssistant, palvelin: str, tunnus: str, versio: str
) -> dict[str, Any]:
    """Hub v5.76 pitkä kysely: Hub vastaa heti, kun aikataulun versio poikkeaa annetusta,
    tai viimeistään PITKA_KYSELY_MAX_S sekunnin kuluttua. Tunnusta ei kirjata lokiin."""
    return await hae(
        hass, palvelin, tunnus, POLKU_TILA,
        parametrit={"odota": versio, "max_s": str(PITKA_KYSELY_MAX_S)},
        aikaraja_s=PITKA_KYSELY_AIKARAJA_S,
    )


async def hae(
    hass: HomeAssistant,
    palvelin: str,
    tunnus: str,
    polku: str,
    parametrit: dict[str, str] | None = None,
    aikaraja_s: float = KYSELY_AIKARAJA_S,
) -> dict[str, Any]:
    """GET siltatunnuksella (tila, aikataulu). Tunnusta ei kirjata lokiin."""
    _kirjaa_kutsu(tunnus)
    istunto = async_get_clientsession(hass)
    url = palvelin.rstrip("/") + polku
    try:
        async with istunto.get(
            url, params=parametrit, headers={OTSAKE_TUNNUS: tunnus}, timeout=aikaraja_s
        ) as vastaus:
            if vastaus.status in (401, 403):
                raise TunnusVirhe("Siltatunnus ei kelpaa", vastaus.status)
            if vastaus.status != 200:
                raise VarttivahtiVirhe(f"Palvelin vastasi {vastaus.status}", vastaus.status)
            data = await vastaus.json()
    except (ClientError, TimeoutError) as err:
        raise VarttivahtiVirhe("Yhteys palvelimeen epäonnistui") from err
    except ValueError as err:
        raise VarttivahtiVirhe("Vastaus ei ole JSON") from err
    if not isinstance(data, dict) or data.get("versio") != RAJAPINTA_VERSIO:
        raise VarttivahtiVirhe("Tuntematon rajapintaversio")
    return data


async def laheta(
    hass: HomeAssistant, palvelin: str, tunnus: str, polku: str, runko: dict[str, Any]
) -> dict[str, Any]:
    """POST siltatunnuksella (kuittaus, lukema, entiteetit, lukemat). Tunnusta ei kirjata lokiin."""
    _kirjaa_kutsu(tunnus)
    istunto = async_get_clientsession(hass)
    url = palvelin.rstrip("/") + polku
    try:
        async with istunto.post(
            url, json=runko, headers={OTSAKE_TUNNUS: tunnus}, timeout=KYSELY_AIKARAJA_S
        ) as vastaus:
            if vastaus.status in (401, 403):
                raise TunnusVirhe("Siltatunnus ei kelpaa", vastaus.status)
            if vastaus.status != 200:
                raise VarttivahtiVirhe(f"Palvelin vastasi {vastaus.status}", vastaus.status)
            data = await vastaus.json()
    except (ClientError, TimeoutError) as err:
        raise VarttivahtiVirhe("Yhteys palvelimeen epäonnistui") from err
    except ValueError as err:
        raise VarttivahtiVirhe("Vastaus ei ole JSON") from err
    return data if isinstance(data, dict) else {}


def _aika(arvo: Any) -> datetime | None:
    if not isinstance(arvo, str):
        return None
    return dt_util.parse_datetime(arvo)


def _luku(arvo: Any) -> float | None:
    """Puuttuva hinta on None, ei nolla. Totuusarvo ei ole luku."""
    if isinstance(arvo, bool) or not isinstance(arvo, (int, float)):
        return None
    return float(arvo)


class VarttivahtiCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Yksi kysely per minuutti; entiteetit vain näyttävät tuloksen."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        super().__init__(
            hass, _LOGGER, name=DOMAIN, update_interval=PAIVITYSVALI, config_entry=entry
        )
        self._palvelin = entry.data[CONF_PALVELIN]
        self._tunnus = entry.data[CONF_TUNNUS]
        self._varaaja: str | None = entry.options.get(CONF_VARAAJA) or None
        self._varaaja_lukko = asyncio.Lock()
        self._toimintatilat: dict[str, str] = {}
        # 0.9.1: sama komento voi tulla sekä minuuttikyselyssä että pitkässä kyselyssä ennen kuittausta.
        self._kasitellyt: deque[str] = deque(maxlen=200)
        # 0.10: yhteyden todennus (binäärianturi «Yhteys Varttivahtiin» ja diagnostiikka)
        self.viimeisin_onnistunut: datetime | None = None
        self.viimeisin_virhe: str | None = None
        self.viimeisin_virhe_aika: datetime | None = None
        self.kuuntelija = None  # Kuuntelija, asetetaan __init__.py:ssä
        self.aikataulu = None  # PaikallinenOhjaus, asetetaan __init__.py:ssä

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await hae_tila(self.hass, self._palvelin, self._tunnus)
        except TunnusVirhe as err:
            if err.kumottu and self.aikataulu is not None:
                # Kumottu tunnus lopettaa myös paikallisen ohjauksen heti (varatila).
                self.aikataulu.tunnus_kumottu_taustalla()
            raise ConfigEntryAuthFailed(str(err)) from err
        except VarttivahtiVirhe as err:
            self.kirjaa_virhe(str(err))
            raise UpdateFailed(str(err)) from err
        self.viimeisin_onnistunut = dt_util.utcnow()
        self._kasittele(data, varaajan_lukema=True)
        return data

    def _kasittele(self, data: dict[str, Any], varaajan_lukema: bool) -> None:
        """Tila-vastaus (minuuttikysely tai pitkä kysely): aikataulun versio ja varaajakomennot."""
        if self.aikataulu is not None:
            # Hub v5.34: aikataulun versio tila-kyselyssä; muuttunut versio haetaan heti.
            self.aikataulu.tila_versio(data.get("aikataulu_versio"))
        komennot = data.get("komennot")
        on_komentoja = isinstance(komennot, list) and bool(komennot)
        if (self._varaaja and varaajan_lukema) or on_komentoja:
            # Taustalla: komennon odotus ei viivästytä antureita. Lukko pitää järjestyksen.
            self.config_entry.async_create_background_task(
                self.hass, self._varaaja_kierros(komennot), f"{DOMAIN}_varaaja"
            )

    def pitka_kysely_vastasi(self, data: Any) -> None:
        """v0.9.1 (Hub v5.76): pitkän kyselyn vastaus käsitellään heti (versio, varaajakomennot, hinnat).
        Varaajan lukema lähetetään vain minuuttikyselyssä (raja 20 / min)."""
        if not isinstance(data, dict):
            return
        self.viimeisin_onnistunut = dt_util.utcnow()
        self._kasittele(data, varaajan_lukema=False)
        # Ei async_set_updated_data: se siirtäisi minuuttikyselyä joka kerta, ja varaajan lukema jäisi lähtemättä.
        self.data = data
        self.async_update_listeners()

    def kirjaa_virhe(self, virhe: str) -> None:
        self.viimeisin_virhe = virhe
        self.viimeisin_virhe_aika = dt_util.utcnow()

    def yhteys_tila(self) -> dict[str, Any]:
        """0.10: yhteys Varttivahtiin. `ok` = onnistunut vastaus viimeisen 3 minuutin aikana."""
        nyt = dt_util.utcnow()
        k = self.kuuntelija
        return {
            "ok": self.viimeisin_onnistunut is not None and nyt - self.viimeisin_onnistunut < timedelta(minutes=3),
            "viimeisin_onnistunut": self.viimeisin_onnistunut.isoformat() if self.viimeisin_onnistunut else None,
            "viimeisin_virhe": self.viimeisin_virhe,
            "viimeisin_virhe_aika": self.viimeisin_virhe_aika.isoformat() if self.viimeisin_virhe_aika else None,
            "pitka_kysely": bool(k and k.kaynnissa and k.kyselyja > 0),
            "komennot_heti": bool(k and k.kaynnissa and k.kyselyja > 0),
        }

    # --- Varaaja: komennot, kuittaus ja lukema (rajapinta v5.26) ---

    async def _varaaja_kierros(self, komennot: Any) -> None:
        async with self._varaaja_lukko:
            # 0.11.2 (katselmointi b): epäonnistuneet kuittaukset yritetään uudelleen ennen uusia komentoja.
            await self._kuittaa_jono()
            if isinstance(komennot, list):
                uudet = [k for k in komennot if not (isinstance(k, dict) and str(k.get("id")) in self._kasitellyt)]
                for k in uudet:
                    if isinstance(k, dict) and k.get("id") is not None:
                        self._kasitellyt.append(str(k["id"]))
                komennot = uudet
            try:
                await kasittele_komennot(
                    self.hass, self._varaaja, komennot, self._kuittaa, self._toimintatilat,
                    este=self._varaaja_este, rajat=self._varaaja_rajat,
                )
                await self._laheta_lukema()
            except Exception:  # noqa: BLE001 – anturit eivät saa kaatua varaajan takia
                _LOGGER.exception("Varaajan käsittely epäonnistui")

    def _varaaja_este(self) -> str | None:
        """0.11.1: varaajakomento vain, kun voimassa oleva aikataulu sallii komennot (sama hätäkatkaisin ja kuiva-ajo
        kuin vaiheilla, vahdeilla ja puhaltimilla). Ei aikataulua, kumottu tunnus tai vanhentunut aikataulu → ei suoriteta."""
        po = self.aikataulu
        at = getattr(po, "aikataulu", None) if po is not None else None
        if po is None or not at:
            return "ei_aikataulua"
        if getattr(po, "tunnus_kumottu", False):
            return "tunnus_kumottu"
        if not at.get("komennot"):
            return "hatakatkaisin"
        if at.get("kuiva_ajo"):
            return "kuiva_ajo"
        asti = dt_util.parse_datetime(at.get("voimassa_asti") or "")
        if asti is None or asti <= dt_util.utcnow():
            return "aikataulu_vanhentunut"
        return None

    def _varaaja_rajat(self) -> dict[str, Any] | None:
        """0.11.1: varaajan paikalliset rajat aikataulusta (rajat.min_c / max_c), °C."""
        po = self.aikataulu
        at = getattr(po, "aikataulu", None) if po is not None else None
        if not at or not self._varaaja:
            return None
        for e in at.get("entiteetit") or []:
            if e.get("entiteetti") == self._varaaja and e.get("rajat"):
                ala, yla = e["rajat"]
                return {"min": ala, "max": yla}
        return None

    async def _kuittaa_jono(self) -> None:
        """Lähetä aiemmin epäonnistuneet kuittaukset (vanhin ensin). Ensimmäinen virhe keskeyttää: loput odottavat."""
        jono = getattr(self, "_kuittaamatta", None)
        while jono:
            if not await self._kuittaa(jono[0], uudelleen=True):
                return
            jono.popleft()

    async def _kuittaa(self, kuittaus: dict[str, Any], uudelleen: bool = False) -> bool:
        """0.11.2 (katselmointi b): komento merkitään käsitellyksi ennen suoritusta (ei kaksoissuoritusta pitkässä
        kyselyssä), joten kuittaus ei saa kadota: epäonnistunut kuittaus jää jonoon (enintään 50) ja lähetetään
        seuraavalla kierroksella. Palauttaa True, kun Varttivahti otti kuittauksen vastaan."""
        if not hasattr(self, "_kuittaamatta"):
            self._kuittaamatta = deque(maxlen=50)
        try:
            vastaus = await laheta(
                self.hass, self._palvelin, self._tunnus, POLKU_KUITTAUS, kuittaus
            )
        except VarttivahtiVirhe as err:
            # Pysyvä hylkäys (4xx paitsi 408/429, esim. tuntematon tai vanhentunut komento) → ei jonoon, ettei jono jumitu.
            pysyva = err.status is not None and 400 <= err.status < 500 and err.status not in (408, 429)
            _LOGGER.warning("Varaajakomennon %s kuittaus epäonnistui%s: %s", kuittaus.get("id"),
                            "" if pysyva else " (yritetään uudelleen)", err)
            if pysyva:
                return True   # käsitelty: ei uudelleenyritystä
            if not uudelleen:
                self._kuittaamatta.append(kuittaus)
            return False
        _LOGGER.info(
            "Varaajakomento %s kuitattu, Varttivahti: %s", kuittaus.get("id"), vastaus.get("tila")
        )
        return True

    async def _laheta_lukema(self) -> None:
        """Varaajan nykytila joka kyselyllä (palvelimen raja 20 / min, kysely 1 / min)."""
        if not self._varaaja:
            return
        luettu = lue_tila(self.hass, self._varaaja)
        if luettu is None:
            _LOGGER.debug("Varaajan tila ei ole saatavilla, lukemaa ei lähetetä")
            return
        muista_toimintatila(self.hass, self._varaaja, self._toimintatilat)
        try:
            await laheta(self.hass, self._palvelin, self._tunnus, POLKU_LUKEMA, luettu)
        except VarttivahtiVirhe as err:
            _LOGGER.debug("Varaajan lukeman lähetys epäonnistui: %s", err)

    # --- Näkymät: palauttavat None, kun tietoa ei saa esittää ajantasaisena ---

    def _tuore(self) -> dict[str, Any] | None:
        data = self.data
        if not data:
            return None
        paivitetty = _aika(data.get("paivitetty"))
        if paivitetty is None or dt_util.utcnow() - paivitetty > TIETO_VANHENEE:
            return None
        return data

    def jakso(self, avain: str) -> dict[str, Any] | None:
        """Hintajakso (`hinta` tai `ennuste_hinta`), vain jos se on voimassa nyt."""
        data = self._tuore()
        jakso = data.get(avain) if data else None
        if not isinstance(jakso, dict) or _luku(jakso.get("snt")) is None:
            return None
        alku = _aika(jakso.get("alku"))
        if alku is None:
            return None
        kesto = jakso.get("kesto")
        if isinstance(kesto, bool) or not isinstance(kesto, (int, float)) or kesto <= 0:
            return None
        nyt = dt_util.utcnow()
        if not (alku <= nyt < alku + timedelta(minutes=kesto)):
            return None
        return jakso

    def hinta_snt(self, avain: str) -> float | None:
        jakso = self.jakso(avain)
        return _luku(jakso["snt"]) if jakso else None

    def seuraava_halpa(self) -> dict[str, Any] | None:
        data = self._tuore()
        jakso = data.get("seuraava_halpa_jakso") if data else None
        if not isinstance(jakso, dict):
            return None
        alku = _aika(jakso.get("alku"))
        if alku is None or alku <= dt_util.utcnow():
            return None
        return jakso

    def totuus(self, avain: str) -> bool | None:
        data = self._tuore()
        arvo = data.get(avain) if data else None
        return arvo if isinstance(arvo, bool) else None

    def nosta_syy(self) -> str | None:
        """Palvelimen antama raakasyy varaajan nostolle (valinnainen kenttä `nosta_varaajaa_syy`)."""
        data = self._tuore()
        arvo = data.get("nosta_varaajaa_syy") if data else None
        return arvo if isinstance(arvo, str) and arvo else None

    def alylataus(self) -> dict[str, Any] | None:
        data = self._tuore()
        arvo = data.get("alylataus") if data else None
        return arvo if isinstance(arvo, dict) else None

    @property
    def paikka(self) -> dict[str, Any]:
        arvo = (self.data or {}).get("paikka")
        return arvo if isinstance(arvo, dict) else {}
