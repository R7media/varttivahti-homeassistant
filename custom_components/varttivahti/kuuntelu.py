"""Pitkä kysely (rajapinta v5.76, integraatio 0.9): Sytytä/Sammuta ja muut aikataulun
muutokset Home Assistantiin sekunneissa.

Tavallinen tila-kysely tehdään minuutin välein, joten käsikomento odotti 0–60 s. Kun Hub
kertoo tila-vastauksessa `odota_tuettu: true`, tämä silmukka pitää yhden kyselyn auki
(`odota` = viimeisin tunnettu aikataulun versio, `max_s` = 25). Hub vastaa heti, kun versio
muuttuu, ja paikallinen ohjaus hakee uuden aikataulun samalla tavalla kuin minuuttikyselyssä.

- Ilman Hubin tukea (`odota_tuettu` puuttuu) mitään ei tehdä: minuuttikysely jatkuu ennallaan.
- Hubin katko, 5xx tai 429: tauko ja uusi yritys; paikallinen ohjaus ei riipu tästä.
- Tunnus kumottu (401/403): silmukka loppuu; minuuttikysely hoitaa uudelleentunnistuksen.
- Hub vastasi heti ilman muutosta (ei odottanut): tauko, ettei kysellä silmukassa.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from .const import (
    PITKA_KYSELY_MIN_KESTO_S,
    PITKA_KYSELY_RAJATAUKO_S,
    PITKA_KYSELY_TAUKO_S,
    PITKA_KYSELY_VIRHETAUKO_S,
)
from .coordinator import TunnusVirhe, VarttivahtiVirhe

_LOGGER = logging.getLogger(__name__)


def tuettu(data: Any) -> bool:
    """Hubin tila-vastaus kertoo pitkän kyselyn tuen."""
    return isinstance(data, dict) and data.get("odota_tuettu") is True


class Kuuntelija:
    """Yhden siltatunnuksen pitkä kysely. `hae(versio)` tekee kyselyn, `tila_data()` antaa
    minuuttikyselyn viimeisimmän vastauksen, `versio()` viimeisimmän tunnetun aikataulun
    version ja `muuttui(versio)` välittää uuden version paikalliselle ohjaukselle."""

    def __init__(
        self,
        hae: Callable[[str], Awaitable[dict[str, Any]]],
        tila_data: Callable[[], Any],
        versio: Callable[[], str | None],
        muuttui: Callable[[Any], None],
        vastasi: Callable[[Any], None] | None = None,
        virhe: Callable[[str], None] | None = None,
        nuku: Callable[[float], Awaitable[None]] = asyncio.sleep,
        kello: Callable[[], float] = time.monotonic,
    ) -> None:
        self._hae = hae
        self._tila_data = tila_data
        self._versio = versio
        self._muuttui = muuttui
        self._vastasi = vastasi
        self._virhe = virhe
        self._nuku = nuku
        self._kello = kello
        self.kyselyja = 0
        self.muutoksia = 0
        self.kaynnissa = True
        self._nahdyt_komennot: set[str] = set()

    def pysayta(self) -> None:
        self.kaynnissa = False

    async def kierros(self) -> float:
        """Yksi kierros. Palauttaa tauon sekunteina ennen seuraavaa (0 = heti)."""
        versio = self._versio()
        if not tuettu(self._tila_data()) or versio is None:
            return PITKA_KYSELY_TAUKO_S  # odotetaan minuuttikyselyä (tuki tai versio)
        alku = self._kello()
        try:
            data = await self._hae(versio)
        except TunnusVirhe:
            self.kaynnissa = False
            return 0
        except VarttivahtiVirhe as err:
            if self._virhe is not None:
                self._virhe(f"pitkä kysely: {err}")
            tauko = PITKA_KYSELY_RAJATAUKO_S if err.status == 429 else PITKA_KYSELY_VIRHETAUKO_S
            _LOGGER.debug("Pitkä kysely epäonnistui (%s); uusi yritys %s s päästä", err, tauko)
            return tauko
        self.kyselyja += 1
        # Uusi varaajakomento (tunniste, jota ei ole nähty): uusi kysely heti. Jo nähty komento ei herätä
        # silmukkaa, vaikka Hub palauttaisi sen uudelleen ennen kuittausta.
        ids = {
            str(k.get("id")) for k in (data.get("komennot") if isinstance(data, dict) else None) or []
            if isinstance(k, dict) and k.get("id") is not None
        } if isinstance(data, dict) and isinstance(data.get("komennot"), list) else set()
        komentoja = bool(ids - self._nahdyt_komennot)
        self._nahdyt_komennot = (self._nahdyt_komennot | ids) if len(self._nahdyt_komennot) < 500 else ids
        if self._vastasi is not None:
            # 0.9.1: koko vastaus koordinaattorille (versio, varaajakomennot, hinnat) – käsittelee myös version
            self._vastasi(data)
        uusi = data.get("aikataulu_versio") if isinstance(data, dict) else None
        if isinstance(uusi, str) and uusi != versio:
            self.muutoksia += 1
            _LOGGER.info("Pitkä kysely: aikataulun versio muuttui; haetaan heti")
            if self._vastasi is None:
                self._muuttui(uusi)
            return 0
        if komentoja:
            return 0  # varaajakomento herätti: uusi kysely heti
        if not tuettu(data):
            return PITKA_KYSELY_TAUKO_S  # Hub lopetti tuen (esim. palautus vanhaan)
        if self._kello() - alku < PITKA_KYSELY_MIN_KESTO_S:
            return PITKA_KYSELY_TAUKO_S  # Hub ei odottanut: ei silmukkaa
        return 0

    async def aja(self) -> None:
        while self.kaynnissa:
            try:
                tauko = await self.kierros()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 – silmukka ei saa kaatua
                _LOGGER.exception("Pitkä kysely epäonnistui")
                tauko = PITKA_KYSELY_VIRHETAUKO_S
            if tauko and self.kaynnissa:
                await self._nuku(tauko)
