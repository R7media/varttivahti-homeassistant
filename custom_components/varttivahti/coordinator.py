"""Hakee Varttivahdin tilan palvelimelta. Hintalogiikka on vain palvelimella."""
from __future__ import annotations

import logging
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
    DOMAIN,
    KYSELY_AIKARAJA_S,
    OTSAKE_TUNNUS,
    PAIVITYSVALI,
    POLKU_TILA,
    RAJAPINTA_VERSIO,
    TIETO_VANHENEE,
)

_LOGGER = logging.getLogger(__name__)


class VarttivahtiVirhe(Exception):
    """Palvelimen vastaus ei kelpaa."""


class TunnusVirhe(VarttivahtiVirhe):
    """Siltatunnus on virheellinen tai kumottu."""


async def hae_tila(hass: HomeAssistant, palvelin: str, tunnus: str) -> dict[str, Any]:
    """Hae tila. Tunnusta ei kirjata lokiin."""
    istunto = async_get_clientsession(hass)
    url = palvelin.rstrip("/") + POLKU_TILA
    try:
        async with istunto.get(
            url, headers={OTSAKE_TUNNUS: tunnus}, timeout=KYSELY_AIKARAJA_S
        ) as vastaus:
            if vastaus.status in (401, 403):
                raise TunnusVirhe("Siltatunnus ei kelpaa")
            if vastaus.status != 200:
                raise VarttivahtiVirhe(f"Palvelin vastasi {vastaus.status}")
            data = await vastaus.json()
    except (ClientError, TimeoutError) as err:
        raise VarttivahtiVirhe("Yhteys palvelimeen epäonnistui") from err
    except ValueError as err:
        raise VarttivahtiVirhe("Vastaus ei ole JSON") from err
    if not isinstance(data, dict) or data.get("versio") != RAJAPINTA_VERSIO:
        raise VarttivahtiVirhe("Tuntematon rajapintaversio")
    return data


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

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await hae_tila(self.hass, self._palvelin, self._tunnus)
        except TunnusVirhe as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except VarttivahtiVirhe as err:
            raise UpdateFailed(str(err)) from err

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
