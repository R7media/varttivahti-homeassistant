"""Puhaltimen paikallinen kosteusohjaus (integraatio 0.11, Hub v5.81).

Aikataulu haetaan parametrilla `paikallinen=puhallin`. Tällöin Hub lähettää puhallinriville
(rooli `puhallin`, `ohjaus_tila: "paikallinen"`) säännön `puhallin` vaiheiden sijaan, ja Home
Assistant ohjaa puhallinta itse kosteusanturin lukeman mukaan. Jos Hub ei pysty antamaan sääntöä,
rivillä on `ohjaus_tila: "hub"`, `puhallin_syy` ja tavalliset vaiheet: silloin ohjataan vaiheilla
kuten ennen.

Päätös (sama järjestys kuin Hubissa):
 1. laite ei saatavilla → ei komentoa
 2. `ohjaa` true ja `kuiva_ajo` false → komento; muuten vain kirjataan «tekisi» (ohjaus tekee)
 3. lukko sovelluksesta (`lukittu_asti`, `lukittu_tila`) → syy `lukko`
 4. saunatauko (`tauko_asti`) → pois, syy `sauna_tauko` (ei, jos `ei_sammuteta`)
 5. kuivatus saunan jälkeen (`kuivatus.asti`, kosteus > `kuivatus.pois_raja`) → päälle, `kuivatus`
 6. `ei_sammuteta` → ei koskaan sammuteta (syy `ei_sammuteta`)
 7. lämpöraja (`lampo_min_c`, `anturi_lampo` alle) → pois / ei käynnistystä, `lampo_esto`
 8. anturi hiljaa → `hiljaa_tila` (pois | ennallaan), syy `hiljaa`
 9. pois päältä: käynnistys `paalle_raja`, `perustaso` (ei max-tauolla), `akuutti_nousu`
10. päällä: `jatko` / `min_kaynti`; pysäytys `pois_raja`; `max_kaynti_min` täynnä → pois ja
    `max_tauko_min` tauko, jonka aikana vain `paalle_raja` ja akuutti nousu käynnistävät.

Kaikki prosentit ovat absoluuttisia. Hintalogiikkaa ei ole täällä.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

PUHALLIN_ROOLI = "puhallin"
PARAMETRIT = {"paikallinen": "puhallin"}

# Päätöksen syykoodit (Hub v5.81, tilaraportin `syy`).
SYY_PAALLE_RAJA = "paalle_raja"
SYY_PERUSTASO = "perustaso"
SYY_AKUUTTI = "akuutti_nousu"
SYY_JATKO = "jatko"
SYY_MIN_KAYNTI = "min_kaynti"
SYY_MAX_TAUKO = "max_kaynti_tauko"
SYY_POIS_RAJA = "pois_raja"
SYY_LAMPO = "lampo_esto"
SYY_LUKKO = "lukko"
SYY_SAUNA = "sauna_tauko"
SYY_KUIVATUS = "kuivatus"
SYY_EI_SAMMUTETA = "ei_sammuteta"
SYY_HILJAA = "hiljaa"
SYYT = (
    SYY_PAALLE_RAJA, SYY_PERUSTASO, SYY_AKUUTTI, SYY_JATKO, SYY_MIN_KAYNTI, SYY_MAX_TAUKO, SYY_POIS_RAJA,
    SYY_LAMPO, SYY_LUKKO, SYY_SAUNA, SYY_KUIVATUS, SYY_EI_SAMMUTETA, SYY_HILJAA,
)

HILJAA_MIN = 30
NOUSU_IKKUNA_MIN = 30
MAX_TAUKO_MIN = 30
SYYT_MAX = 10
# Lukemahistorian yläraja anturia kohden (akuutti nousu); ikä rajataan nousu-ikkunaan.
HISTORIA_MAX = 500


def _aika(arvo: Any) -> datetime | None:
    if not isinstance(arvo, str):
        return None
    aika = dt_util.parse_datetime(arvo)
    if aika is None or aika.tzinfo is None:
        return None
    return dt_util.as_utc(aika)


def _luku(arvo: Any) -> float | None:
    if isinstance(arvo, bool) or not isinstance(arvo, (int, float)):
        return None
    arvo = float(arvo)
    return arvo if math.isfinite(arvo) else None


def _positiivinen(arvo: Any) -> float | None:
    luku = _luku(arvo)
    return luku if luku is not None and luku > 0 else None


def _anturi(arvo: Any) -> str | None:
    return arvo if isinstance(arvo, str) and arvo.startswith("sensor.") and len(arvo) > 7 else None


def jasenna(raaka: Any, rivi: dict[str, Any]) -> dict[str, Any] | None:
    """Hubin `puhallin`-sääntö → normalisoitu muoto, tai None (ei kelpaa → ohjataan vaiheilla).
    Ajat pidetään ISO-merkkijonoina (tallennettavissa). Tuntemattomat kentät ohitetaan."""
    if not isinstance(raaka, dict) or rivi.get("ohjaus_tila") == "hub":
        return None
    anturi = _anturi(raaka.get("anturi"))
    r = raaka.get("rajat")
    if anturi is None or not isinstance(r, dict):
        return None
    paalle, pois = _luku(r.get("paalle_raja")), _luku(r.get("pois_raja"))
    if paalle is None or pois is None or pois > paalle:
        return None  # hystereesi ristissä: laite heiluisi
    jatko = _luku(r.get("jatko_raja"))
    if jatko is None or jatko < pois:
        jatko = pois
    lukko_asti, lukko_tila = _aika(raaka.get("lukittu_asti")), raaka.get("lukittu_tila")
    if lukko_tila not in ("paalle", "pois"):
        lukko_asti, lukko_tila = None, None
    kuivatus = None
    k = raaka.get("kuivatus")
    if isinstance(k, dict) and _luku(k.get("pois_raja")) is not None and _aika(k.get("asti")) is not None:
        kuivatus = {"pois_raja": _luku(k["pois_raja"]), "asti": _aika(k["asti"]).isoformat()}
    tauko = _aika(raaka.get("tauko_asti"))
    hiljaa_tila = raaka.get("hiljaa_tila")
    syyt = raaka.get("syyt")
    return {
        "anturi": anturi,
        "anturi_lampo": _anturi(raaka.get("anturi_lampo")),
        "perustaso": _luku(raaka.get("perustaso")),
        "rajat": {
            "paalle_raja": paalle,
            "pois_raja": pois,
            "jatko_raja": jatko,
            "kaynnistys_perustasosta": _luku(r.get("kaynnistys_perustasosta")),
            "nousu_rh": _positiivinen(r.get("nousu_rh")),
            "nousu_ikkuna_min": _positiivinen(r.get("nousu_ikkuna_min")) or NOUSU_IKKUNA_MIN,
            "min_kaynti_min": _positiivinen(r.get("min_kaynti_min")) or 0.0,
            "max_kaynti_min": _positiivinen(r.get("max_kaynti_min")),  # None = ei rajaa
            "max_tauko_min": _positiivinen(r.get("max_tauko_min")) or MAX_TAUKO_MIN,
            "lampo_min_c": _luku(r.get("lampo_min_c")),
        },
        "ei_sammuteta": raaka.get("ei_sammuteta") is True,
        "lukittu_asti": lukko_asti.isoformat() if lukko_asti else None,
        "lukittu_tila": lukko_tila,
        "tauko_asti": tauko.isoformat() if tauko else None,
        "kuivatus": kuivatus,
        "hiljaa_min": _positiivinen(raaka.get("hiljaa_min")) or HILJAA_MIN,
        # Ei koskaan «paalle»: tuntematon → ennallaan (ei kosketa laitteeseen).
        "hiljaa_tila": "pois" if hiljaa_tila == "pois" else "ennallaan",
        "opittu_versio": raaka.get("opittu_versio") if isinstance(raaka.get("opittu_versio"), str) else None,
        # Komennetaan vain, kun ohjaa on nimenomaan true eikä kuiva_ajo ole true.
        "ohjaa": raaka.get("ohjaa") is True,
        "kuiva_ajo": raaka.get("kuiva_ajo") is True,
        "suojattu": rivi.get("suojattu") is True,
        "syyt": [str(s) for s in syyt if isinstance(s, (str, int, float))][:SYYT_MAX] if isinstance(syyt, list) else [],
    }


def lue_lukema(
    hass: HomeAssistant, anturi: str | None, hiljaa_min: float, nyt: datetime, lampo: bool = False
) -> tuple[float | None, datetime | None]:
    """(arvo, aika), tai (None, None) = anturi hiljaa: ei lukemaa, ei saatavilla, ei-numeerinen tai
    vanhempi kuin hiljaa_min. Lämpö °F → °C."""
    if anturi is None:
        return None, None
    tila = hass.states.get(anturi)
    if tila is None or tila.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return None, None
    try:
        arvo = float(tila.state)
    except (TypeError, ValueError):
        return None, None
    if not math.isfinite(arvo):
        return None, None
    if lampo and tila.attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "°F":
        arvo = (arvo - 32.0) * 5.0 / 9.0
    aika = getattr(tila, "last_reported", None) or tila.last_updated
    if aika is None or (nyt - aika).total_seconds() > hiljaa_min * 60:
        return None, None
    return arvo, aika


def akuutti_nousu(p: dict[str, Any], lukema: float, historia: list[tuple[datetime, float]], nyt: datetime) -> bool:
    """Viimeisin lukema ≥ ikkunan (nousu_ikkuna_min) pienin lukema + nousu_rh."""
    nousu = p["rajat"]["nousu_rh"]
    if nousu is None:
        return False
    raja = nyt - timedelta(minutes=p["rajat"]["nousu_ikkuna_min"])
    ikkuna = [v for t, v in historia if t >= raja] + [lukema]
    return lukema >= min(ikkuna) + nousu


def _saanto(
    p: dict[str, Any],
    nyt: datetime,
    paalla: bool,
    lukema: float | None,
    lampo: float | None,
    historia: list[tuple[datetime, float]],
    kesto_min: float,
    max_tauko_asti: datetime | None,
) -> tuple[str | None, str]:
    """Säännöt 7–10: (haluttu 'paalle' | 'pois' | None = ennallaan, syy)."""
    r = p["rajat"]
    if r["lampo_min_c"] is not None and lampo is not None and lampo < r["lampo_min_c"]:
        return "pois", SYY_LAMPO
    if lukema is None:
        return (None if p["hiljaa_tila"] == "ennallaan" else "pois"), SYY_HILJAA
    if not paalla:
        tauolla = max_tauko_asti is not None and nyt < max_tauko_asti
        if lukema >= r["paalle_raja"]:
            return "paalle", SYY_PAALLE_RAJA
        if not tauolla and r["kaynnistys_perustasosta"] is not None and lukema >= r["kaynnistys_perustasosta"]:
            return "paalle", SYY_PERUSTASO
        if akuutti_nousu(p, lukema, historia, nyt):
            return "paalle", SYY_AKUUTTI
        return "pois", SYY_MAX_TAUKO if tauolla else SYY_POIS_RAJA
    if r["max_kaynti_min"] is not None and kesto_min >= r["max_kaynti_min"]:
        return "pois", SYY_MAX_TAUKO
    if lukema >= r["jatko_raja"]:
        return "paalle", SYY_JATKO
    if kesto_min < r["min_kaynti_min"]:
        return "paalle", SYY_MIN_KAYNTI
    if lukema <= r["pois_raja"]:
        return "pois", SYY_POIS_RAJA
    return "paalle", SYY_JATKO  # pois_raja < lukema < jatko_raja: hystereesi, jatketaan


def paatos(
    p: dict[str, Any],
    nyt: datetime,
    paalla: bool | None,
    lukema: float | None,
    lampo: float | None = None,
    historia: list[tuple[datetime, float]] | None = None,
    kesto_min: float = 0.0,
    max_tauko_asti: datetime | None = None,
) -> dict[str, Any]:
    """Puhaltimen päätös: {haluttu, toimi, syy}. `toimi` = komento nyt (None = ei mitään: laite ei
    saatavilla, ennallaan tai jo halutussa tilassa). `paalla` None = laite ei saatavilla."""
    if paalla is None:
        return {"haluttu": None, "toimi": None, "syy": None}

    def tulos(haluttu: str | None, syy: str) -> dict[str, Any]:
        toimi = haluttu if haluttu is not None and (haluttu == "paalle") != paalla else None
        return {"haluttu": haluttu, "toimi": toimi, "syy": syy}

    lukko = _aika(p.get("lukittu_asti"))
    if lukko is not None and nyt < lukko and p.get("lukittu_tila") in ("paalle", "pois"):
        return tulos(p["lukittu_tila"], SYY_LUKKO)
    tauko = _aika(p.get("tauko_asti"))
    if tauko is not None and nyt < tauko and not p["ei_sammuteta"]:
        return tulos("pois", SYY_SAUNA)
    k = p.get("kuivatus")
    if k and nyt < _aika(k["asti"]) and lukema is not None and lukema > k["pois_raja"]:
        return tulos("paalle", SYY_KUIVATUS)
    haluttu, syy = _saanto(p, nyt, paalla, lukema, lampo, historia or [], kesto_min, max_tauko_asti)
    if haluttu == "pois" and paalla and p["ei_sammuteta"]:
        return tulos(None, SYY_EI_SAMMUTETA)
    return tulos(haluttu, syy)
