"""Paikallinen ohjaus (rajapinta v5.34, vahdit v5.57): Hub laatii aikataulun, Home Assistant suorittaa.

Aivot Hubissa, kädet kotona. Integraatio
1) ilmoittaa Hubille ohjattavat HA-entiteetit (climate, light, switch), kun ne muuttuvat,
2) hakee aikataulun heti, kun tila-kyselyn `aikataulu_versio` muuttuu, muuten 15 minuutin
   välein ja `voimassa_asti`-hetkellä, ja tallentaa sen (Store), jotta ohjaus jatkuu
   HA:n uudelleenkäynnistyksen ja Hubin katkon (5xx, verkko) yli `voimassa_asti`-hetkeen asti,
3) suorittaa vaiheet paikallisesti HA:n palveluilla omalla ajastimella; vaiheiden väleissä
   entiteetti palaa `lepotila`an (ellei seuraava vaihe ala samalla hetkellä),
4) kuittaa jokaisen vaiheen LUETULLA tilalla (pyydettyä arvoa ei kopioida) ja pitää
   kuittaukset jonossa, kun Hub ei vastaa (lepotilaa ei kuitata: sillä ei ole vaihetunnusta),
5) siirtyy varatilaan, kun aikataulu loppuu eikä uutta saada,
6) lopettaa ohjauksen heti ja siirtyy varatilaan, kun Hub vastaa 401 (tunnus kumottu),
7) (v0.4, Hub v5.36/v5.37) ilmoittaa listassa myös lämpö-, kosteus- ja läsnäoloanturit ja
   laitteen `laite_tunniste`n, ja lähettää liitettyjen anturien lukemat (anturit.py),
8) (v0.7, Hub v5.57) ohjaa vahdit (rooli `vahti`, esim. pakkasvahti) paikallisesti HA-anturin
   lukeman mukaan: rajat ja hystereesi, min_kaynti/min_tauko, hiljaisen anturin tila.
   Komento vain, kun `ohjaa` on true; muuten kirjataan «tekisi». Vahti voittaa vaiheet.
9) (v0.8, Hub v5.73/v5.60) raportoi ohjattavien laitteiden tilan (`/ha/tilat`, tilat.py) ja
   lisää entiteettilistan Shelly-riveille `kanava`n (saman fyysisen lähdön tunnistus).
10) (v0.11, Hub v5.81) hakee aikataulun parametrilla `paikallinen=puhallin` ja ohjaa puhaltimen
   paikallisesti kosteusanturin mukaan (puhallin.py), kun rivillä on kelvollinen `puhallin`-sääntö.
   Tällaista riviä ei ohjata vaiheilla, lepotilalla eikä varatilalla (kuten vahti).

Turvat:
- `komennot: false` → ei suoriteta mitään, vain kirjataan. `kuiva_ajo` → ei suoriteta,
  kuitataan `kuiva: true`. Puuttuva tai muu kuin totuusarvo tulkitaan turvalliseen suuntaan.
- `suojattu` → entiteettiä ei koskaan ohjata.
- Termostaatin tavoite rajataan paikallisesti `rajat.min_c..max_c` (ja laitteen omiin rajoihin).
- Käyttäjän käsinmuutos voittaa seuraavaan vaiheeseen tai lepotilan rajaan asti
  (tunnistus kontekstista).
- Hintalogiikkaa ei ole täällä: vain Hubin laatiman aikataulun suoritus.
"""
from __future__ import annotations

import asyncio
import logging
import math
from collections import Counter, deque
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    ATTR_SUPPORTED_FEATURES,
    ATTR_TEMPERATURE,
    EVENT_STATE_CHANGED,
    STATE_OFF,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Context, Event, HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ENTITEETIT,
    AIKATAULU_HAKUVALI,
    AIKATAULU_VERSIO,
    DOMAIN,
    ENTITEETIT_MAX,
    ENTITEETIT_VIIVE_S,
    KUITTAUS_ERA,
    KUITTAUS_IKA_MAX,
    KUITTAUS_JONO_MAX,
    POLKU_AIKATAULU,
    POLKU_ENTITEETIT,
    POLKU_KUITTAUS,
    VAHTI_TARKISTUS,
)
from .anturit import (
    ANTURIT,
    LUOKKA_JARJESTYS,
    AnturiLukemat,
    laite_tunniste,
    laiteluokka,
    liitetyt_anturit,
    on_anturi,
    shelly_kanava,
)
from .diagnostiikka import Ohjausloki
from . import puhallin as P
from .coordinator import TunnusVirhe, VarttivahtiVirhe, hae, laheta
from .tilat import SYY_EHTO, SYY_HILJAA, SYY_KUIVA, TilaRaportti
from .varaaja import celsiuksiksi, jarjestelman_yksikkoon

_LOGGER = logging.getLogger(__name__)

OHJATTAVAT = ("climate", "light", "switch")
TOIMET = ("paalle", "pois", "aseta_c")
VARATILAT = ("normaali", "ha_oma")

# climate-entiteetin ominaisuudet (ClimateEntityFeature) ja attribuutit.
OMINAISUUS_TAVOITE = 1
OMINAISUUS_POIS = 128
OMINAISUUS_PAALLE = 256
ATTR_HVAC_TILAT = "hvac_modes"
ATTR_MIN = "min_temp"
ATTR_MAX = "max_temp"
HVAC_LAMMITYS = "heat"

# Termostaatti vahvistaa tavoitteen ±0,5 °C:n tarkkuudella (kuten varaaja.py).
TOLERANSSI_C = 0.5
ODOTUS_S = 15.0
ODOTUS_VALI_S = 1.0
PALVELU_AIKARAJA_S = 30.0
# Oman kutsun jälkeen laite voi raportoida tilansa vielä omalla kontekstillaan (esim.
# Zigbee-raportti). Tämän ajan sisällä muutos ei ole käyttäjän käsinmuutos.
OMA_ARMONAIKA_S = ODOTUS_S + 10.0
OMAT_KONTEKSTIT_MAX = 1000
# Kuittaukseen kelpaava tavoite (°C); muu = None, ei arvausta.
TAVOITE_RAJAT = (0.0, 100.0)

TALLENNE_VERSIO = 1
# Lepotilan tunniste tilassa: ei Hubin vaihetunnus, siksi ei kuitata.
LEPO_ETULIITE = "lepo@"
VERSIO_PITUUS = 16


class OhjausVirhe(Exception):
    """Vaihetta ei voi suorittaa tällä entiteetillä."""


# --- Aikataulun tarkistus ---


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


def _rajat(raaka: Any) -> tuple[float | None, float | None] | None:
    if not isinstance(raaka, dict):
        return None
    ala, yla = _luku(raaka.get("min_c")), _luku(raaka.get("max_c"))
    if ala is not None and yla is not None and ala > yla:
        return None
    return ala, yla


def _vaihe(raaka: Any, verkkotunnus: str) -> dict[str, Any] | None:
    if not isinstance(raaka, dict):
        return None
    vid = raaka.get("id")
    alku, loppu = _aika(raaka.get("alku")), _aika(raaka.get("loppu"))
    toimi = raaka.get("toimi")
    if not isinstance(vid, str) or not vid or alku is None or loppu is None or loppu <= alku:
        return None
    if toimi not in TOIMET:
        return None
    arvo = _luku(raaka.get("arvo"))
    if toimi == "aseta_c" and (verkkotunnus != "climate" or arvo is None):
        return None
    syy = raaka.get("syy")
    return {
        "id": vid,
        "alku": alku.isoformat(),
        "loppu": loppu.isoformat(),
        "toimi": toimi,
        "arvo": arvo,
        "syy": syy if isinstance(syy, str) else None,
        "ehto": _ehto(raaka.get("ehto")) if toimi == "aseta_c" else None,
    }


EHTO_VANHA_MIN = 30
EHTO_TARKISTUS_S = 300


def _ehto(raaka: Any) -> dict[str, Any] | None:
    """Hub v5.41 (Nikon päätös B, 13.12.2026): huoneanturin ehto aseta_c-vaiheelle.
    { anturi: sensor.*, kun: 'alle'|'yli', c, vanha_min }. Kelpaamaton ehto ohitetaan:
    vaihe suoritetaan kuten ilman ehtoa (ehto vain rajoittaa, ei koskaan lisää ohjausta)."""
    if not isinstance(raaka, dict):
        return None
    anturi, kun, c = raaka.get("anturi"), raaka.get("kun"), _luku(raaka.get("c"))
    if not isinstance(anturi, str) or not anturi.startswith("sensor.") or kun not in ("alle", "yli") or c is None:
        return None
    vanha = _luku(raaka.get("vanha_min"))
    return {"anturi": anturi, "kun": kun, "c": c, "vanha_min": vanha if vanha and vanha > 0 else EHTO_VANHA_MIN}


def ehto_tayttyy(hass: HomeAssistant, ehto: dict[str, Any] | None, nyt: datetime) -> bool | None:
    """True = vaihe suoritetaan, False = ehto ei täyty tuoreella lukemalla (lepotila),
    None = ei ehtoa tai lukema puuttuu / ei saatavilla / vanha → suoritetaan kuten ilman ehtoa."""
    if not ehto:
        return None
    tila = hass.states.get(ehto["anturi"])
    if tila is None or tila.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return None
    try:
        arvo = float(tila.state)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(arvo):
        return None
    aika = getattr(tila, "last_reported", None) or tila.last_updated
    if aika is None or (nyt - aika).total_seconds() > ehto["vanha_min"] * 60:
        return None
    return arvo < ehto["c"] if ehto["kun"] == "alle" else arvo > ehto["c"]


def ehtovaihe(entiteetti: dict[str, Any], vaihe: dict[str, Any]) -> dict[str, Any] | None:
    """Ehto ei täyty: toimitaan kuin vaihetta ei olisi, eli lepotila (normaali_c). Oma tunniste,
    jotta palataan vaiheeseen, kun ehto taas täyttyy. Ilman lepotilaa ei kosketa."""
    lepo = entiteetti.get("lepotila")
    if not lepo:
        return None
    return {"id": f"{LEPO_ETULIITE}ehto:{vaihe['id']}", "toimi": lepo["toimi"], "arvo": lepo["arvo"], "syy": "ehto_ei_tayty", "lepo": True}


def _lepotila(raaka: Any, verkkotunnus: str) -> dict[str, Any] | None:
    """Vaiheiden välin tila: {toimi, arvo} tai None (= ei kosketa). Hub v5.34:
    valaistus/puhallin {toimi: "pois"}, lattialämmitys {toimi: "aseta_c", arvo: normaali_c},
    suojattu ja rele null. Kelpaamaton tulkitaan turvalliseen suuntaan: ei kosketa."""
    if not isinstance(raaka, dict):
        return None
    toimi = raaka.get("toimi")
    if toimi not in TOIMET:
        return None
    arvo = _luku(raaka.get("arvo"))
    if toimi == "aseta_c" and (verkkotunnus != "climate" or arvo is None):
        return None
    return {"toimi": toimi, "arvo": arvo if toimi == "aseta_c" else None}


def _versio(arvo: Any) -> str | None:
    """Hubin `aikataulu_versio`: 16 heksamerkkiä, muuten None."""
    if not isinstance(arvo, str) or len(arvo) != VERSIO_PITUUS:
        return None
    try:
        int(arvo, 16)
    except ValueError:
        return None
    return arvo.lower()


# --- Vahdit (Hub v5.57) ---

VAHTI_ROOLI = "vahti"
VAHTI_SUUNNAT = ("alle", "yli")
HILJAA_TILAT = ("paalle", "pois", "ennallaan")
VAHTI_HILJAA_MIN = 30  # jos Hub ei kerro hiljaa_min-arvoa
VAHTI_SYYT_MAX = 10


def _vahti(raaka: Any, rivi: dict[str, Any]) -> dict[str, Any] | None:
    """Hub v5.57: vahdin (esim. pakkasvahti) asetukset entiteettirivillä, rooli `vahti`.
    { id, nimi, mitta, suunta, paalle_raja, pois_raja, min_kaynti_min, min_tauko_min,
    hiljaa_min, hiljaa_tila, anturi, kaytossa, ohjaa, kuiva_ajo, syyt }.
    Kelpaamaton vahti → None (ei ohjata mitään). Tuntemattomat kentät ohitetaan."""
    if not isinstance(raaka, dict):
        return None
    anturi, suunta = raaka.get("anturi"), raaka.get("suunta")
    paalle, pois = _luku(raaka.get("paalle_raja")), _luku(raaka.get("pois_raja"))
    if not isinstance(anturi, str) or not anturi.startswith("sensor.") or suunta not in VAHTI_SUUNNAT:
        return None
    if paalle is None or pois is None:
        return None
    # Hystereesi väärin päin (raja-arvot ristissä) → laite heiluisi: ei kelpaa.
    if (suunta == "alle" and paalle > pois) or (suunta == "yli" and paalle < pois):
        return None

    def ei_negatiivinen(arvo: Any) -> float:
        luku = _luku(arvo)
        return luku if luku is not None and luku > 0 else 0.0

    hiljaa = _luku(raaka.get("hiljaa_min"))
    hiljaa_tila = raaka.get("hiljaa_tila")
    syyt = raaka.get("syyt")
    return {
        "id": raaka.get("id") if isinstance(raaka.get("id"), (str, int)) and not isinstance(raaka.get("id"), bool) else None,
        "nimi": raaka.get("nimi") if isinstance(raaka.get("nimi"), str) else None,
        "mitta": raaka.get("mitta") if raaka.get("mitta") in ("lampotila", "kosteus") else None,
        "suunta": suunta,
        "paalle_raja": paalle,
        "pois_raja": pois,
        "min_kaynti_min": ei_negatiivinen(raaka.get("min_kaynti_min")),
        "min_tauko_min": ei_negatiivinen(raaka.get("min_tauko_min")),
        "hiljaa_min": hiljaa if hiljaa is not None and hiljaa > 0 else VAHTI_HILJAA_MIN,
        # Tuntematon hiljaa_tila → ennallaan (ei koske laitteeseen).
        "hiljaa_tila": hiljaa_tila if hiljaa_tila in HILJAA_TILAT else "ennallaan",
        "anturi": anturi,
        "kaytossa": raaka.get("kaytossa") is not False,
        # Komennetaan vain, kun ohjaa on nimenomaan true eikä kuiva_ajo ole true.
        "ohjaa": raaka.get("ohjaa") is True,
        "kuiva_ajo": raaka.get("kuiva_ajo") is True,
        # Vahtirivillä ei yleensä ole suojattu-kenttää; vain nimenomainen true estää ohjauksen.
        "suojattu": rivi.get("suojattu") is True,
        "syyt": [str(s) for s in syyt if isinstance(s, (str, int, float))][:VAHTI_SYYT_MAX]
        if isinstance(syyt, list) else [],
    }


def vahti_lukema(hass: HomeAssistant, vahti: dict[str, Any], nyt: datetime) -> float | None:
    """Vahdin anturin lukema numerona, tai None = anturi hiljaa (ei lukemaa, ei saatavilla,
    ei-numeerinen tai vanhempi kuin hiljaa_min). °F-lämpö muunnetaan celsiuksiksi."""
    tila = hass.states.get(vahti["anturi"])
    if tila is None or tila.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return None
    try:
        arvo = float(tila.state)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(arvo):
        return None
    if vahti.get("mitta") != "kosteus" and tila.attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "°F":
        arvo = (arvo - 32.0) * 5.0 / 9.0
    aika = getattr(tila, "last_reported", None) or tila.last_updated
    if aika is None or (nyt - aika).total_seconds() > vahti["hiljaa_min"] * 60:
        return None
    return arvo


def vahti_haluttu(vahti: dict[str, Any], lukema: float | None) -> tuple[str | None, str]:
    """Haluttu tila lukeman perusteella: ('paalle' | 'pois' | None = ennallaan, syy)."""
    if lukema is None:
        hiljaa = vahti["hiljaa_tila"]
        return (None if hiljaa == "ennallaan" else hiljaa), f"anturi hiljaa, hiljaa_tila {hiljaa}"
    p, q = vahti["paalle_raja"], vahti["pois_raja"]
    if vahti["suunta"] == "alle":
        paalle, pois, mp, mq = lukema <= p, lukema >= q, "≤", "≥"
    else:
        paalle, pois, mp, mq = lukema >= p, lukema <= q, "≥", "≤"
    if paalle and not pois:
        return "paalle", f"lukema {lukema:g} {mp} {p:g}"
    if pois and not paalle:
        return "pois", f"lukema {lukema:g} {mq} {q:g}"
    return None, f"lukema {lukema:g} rajojen välissä"


def vahti_paatos(hass: HomeAssistant, vahti: dict[str, Any], eid: str, nyt: datetime) -> dict[str, Any]:
    """Vahdin päätös: {haluttu, toimi, syy, paalla, hiljaa}. `toimi` on komento, joka tehdään nyt
    (None = ei mitään: ennallaan, jo halutussa tilassa, laite ei saatavilla tai
    min_kaynti/min_tauko kesken). `paalla` = laitteen nykyinen tila (None = ei tiedossa)."""
    lukema = vahti_lukema(hass, vahti, nyt)
    hiljaa = lukema is None
    haluttu, syy = vahti_haluttu(vahti, lukema)
    laite = hass.states.get(eid)
    if laite is None or laite.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return {"haluttu": haluttu, "toimi": None, "syy": f"{syy}; laite ei saatavilla", "paalla": None, "hiljaa": hiljaa}
    paalla = laite.state != STATE_OFF
    tulos = {"haluttu": haluttu, "toimi": None, "syy": syy, "paalla": paalla, "hiljaa": hiljaa}
    if haluttu is None or paalla == (haluttu == "paalle"):
        return tulos  # ennallaan tai jo halutussa tilassa: ei turhaa komentoa
    raja_min = vahti["min_kaynti_min"] if paalla else vahti["min_tauko_min"]
    kesto_s = (nyt - laite.last_changed).total_seconds()
    if kesto_s < raja_min * 60:
        tulos["syy"] = f"{syy}; {'min_kaynti' if paalla else 'min_tauko'} kesken ({kesto_s / 60:.1f}/{raja_min:g} min)"
        return tulos
    tulos["toimi"] = haluttu
    return tulos


def vahti_entiteetit(at: dict[str, Any] | None) -> set[str]:
    """Vahtien entiteetit: näitä ei ohjata aikataulun vaiheilla eikä varatilalla (vahti voittaa)."""
    if not at:
        return set()
    return {e["entiteetti"] for e in at["entiteetit"] if e.get("rooli") == VAHTI_ROOLI or e.get("vahti")}


def puhallin_entiteetit(at: dict[str, Any] | None) -> set[str]:
    """0.11: paikallisesti ohjattavat puhaltimet (kelvollinen `puhallin`-sääntö)."""
    if not at:
        return set()
    return {e["entiteetti"] for e in at["entiteetit"] if e.get("puhallin")}


def paikalliset_entiteetit(at: dict[str, Any] | None) -> set[str]:
    """Vahdit ja paikalliset puhaltimet: näitä ei ohjata vaiheilla, lepotilalla eikä varatilalla."""
    return vahti_entiteetit(at) | puhallin_entiteetit(at)


# 0.11.2: yhden laitekutsun aikaraja vaiheiden suorituksessa (s).
KUTSU_AIKARAJA_S = 20.0

# 0.11.1: pysäyttävä aikataulu ilman voimassa_asti-hetkeä on voimassa näin kauan (sen jälkeen varatila / uusi haku).
PYSAYTYS_VOIMASSA = timedelta(minutes=15)


def tarkista_aikataulu(data: Any) -> dict[str, Any] | None:
    """Palvelimen aikataulu → normalisoitu muoto, tai None jos se ei kelpaa.

    Turvallinen tulkinta (Hub v5.34 vahvisti): puuttuva `suojattu` = suojattu, puuttuva
    `komennot` = ei komentoja, puuttuva `kuiva_ajo` = kuiva-ajo. Suoritus vain, kun
    `komennot` on true ja `kuiva_ajo` false; entiteetti on suojattu, ellei `suojattu`
    ole nimenomaan false.
    """
    if not isinstance(data, dict) or data.get("versio") != AIKATAULU_VERSIO:
        return None
    asti = _aika(data.get("voimassa_asti"))
    # 0.11.1 (🔴 katselmointi 14.12.2026): hätäkatkaisin tai kuiva-ajo ilman voimassa_asti-hetkeä hylättiin «kelpaamattomana»,
    # jolloin integraatio jatkoi VANHALLA aikataululla (komennot sallittu) ja vahdit ja puhaltimet ohjasivat edelleen.
    # Pysäyttävä aikataulu otetaan aina käyttöön: voimassa lyhyen ajan (haetaan pian uudelleen), komennot pois.
    # Vain nimenomainen pysäytys (komennot false tai kuiva_ajo true) ja puuttuva/null voimassa_asti; rikkinäistä aikaa ei arvata.
    pysayttava = data.get("komennot") is False or data.get("kuiva_ajo") is True
    if asti is None:
        if not pysayttava or data.get("voimassa_asti") is not None:
            return None
        asti = dt_util.utcnow() + PYSAYTYS_VOIMASSA
    optimi = data.get("optimi") is True
    # Hub v5.70/v5.71: ilman Optimia lisäpaketit avaavat omat roolinsa (puhallin, vahti; tukirooli anturi).
    pr = data.get("paketti_roolit")
    paketti_roolit = {x for x in pr if isinstance(x, str)} if isinstance(pr, list) else set()
    entiteetit: list[dict[str, Any]] = []
    raaka_lista = data.get("entiteetit") if (optimi or paketti_roolit) else []
    for raaka in raaka_lista if isinstance(raaka_lista, list) else []:
        if not isinstance(raaka, dict):
            continue
        if not optimi and raaka.get("rooli") not in paketti_roolit:
            continue
        eid = raaka.get("entiteetti")
        if not isinstance(eid, str) or eid.split(".", 1)[0] not in OHJATTAVAT or "." not in eid:
            continue
        verkkotunnus = eid.split(".", 1)[0]
        vt = raaka.get("varatila") if isinstance(raaka.get("varatila"), dict) else {}
        tyyppi = vt.get("tyyppi") if vt.get("tyyppi") in VARATILAT else "ha_oma"
        raaka_vaiheet = raaka.get("vaiheet")
        vaiheet = [v for v in (_vaihe(x, verkkotunnus) for x in (raaka_vaiheet if isinstance(raaka_vaiheet, list) else [])) if v]
        vaiheet.sort(key=lambda v: v["alku"])
        entiteetit.append(
            {
                "entiteetti": eid,
                "rooli": raaka.get("rooli") if isinstance(raaka.get("rooli"), str) else None,
                "huone": raaka.get("huone") if isinstance(raaka.get("huone"), str) else None,
                "suojattu": raaka.get("suojattu") is not False,
                "varatila": {"tyyppi": tyyppi, "arvo": _luku(vt.get("arvo"))},
                "rajat": _rajat(raaka.get("rajat")),
                "lepotila": _lepotila(raaka.get("lepotila"), verkkotunnus),
                "vaiheet": vaiheet,
                # Hub v5.57: vahti (rooli `vahti`, vaiheet tyhjä lista). Muilla rooleilla None.
                "vahti": _vahti(raaka.get("vahti"), raaka) if raaka.get("rooli") == VAHTI_ROOLI else None,
                # Hub v5.81: puhaltimen paikallinen sääntö (`ohjaus_tila` paikallinen). None = vaiheet.
                "puhallin": P.jasenna(raaka.get("puhallin"), raaka) if raaka.get("rooli") == P.PUHALLIN_ROOLI else None,
                "puhallin_syy": raaka.get("puhallin_syy") if isinstance(raaka.get("puhallin_syy"), str) else None,
            }
        )
    laadittu = _aika(data.get("laadittu"))
    return {
        "versio": AIKATAULU_VERSIO,
        "laadittu": laadittu.isoformat() if laadittu else None,
        "voimassa_asti": asti.isoformat(),
        # Puuttuva tai muu kuin totuusarvo → turvallinen suunta (Hub v5.34 vahvisti).
        "komennot": data.get("komennot") is True,
        "kuiva_ajo": data.get("kuiva_ajo") is not False,
        "optimi": optimi,
        "entiteetit": entiteetit,
    }


def vaiheen_avain(vaihe: dict[str, Any]) -> str:
    """0.9: vaiheen sisältö (tunniste, alku, toimi, arvo). Hub voi käyttää samaa tunnistetta uudelle
    sisällölle (esim. ryhmän käsikomento Sytytä → Sammuta); silloin vaihe sovelletaan uudelleen."""
    return "|".join(str(vaihe.get(k)) for k in ("id", "alku", "toimi", "arvo"))


def sama_vaihe(tila: dict[str, Any] | None, vaihe: dict[str, Any]) -> bool:
    """Onko tämä vaihe jo sovellettu (tai ohitettu käsinmuutoksen takia). 0.8:n tallenne ilman avainta
    sovelletaan kerran uudelleen: sen tunnisteella ei voi erottaa saman tunnisteen uutta käsikomentoa."""
    return bool(tila) and tila.get("avain") == vaiheen_avain(vaihe)


def aktiivinen_vaihe(entiteetti: dict[str, Any], nyt: datetime) -> dict[str, Any] | None:
    for vaihe in entiteetti["vaiheet"]:
        if _aika(vaihe["alku"]) <= nyt < _aika(vaihe["loppu"]):
            return vaihe
    return None


def lepovaihe(entiteetti: dict[str, Any], nyt: datetime) -> dict[str, Any] | None:
    """Vaiheiden välissä (edellinen vaihe on päättynyt, mikään ei ole käynnissä):
    lepotila näennäisvaiheena. Tunniste sidotaan edellisen vaiheen loppuun, joten
    sama väli sovelletaan vain kerran ja käsinmuutos voittaa seuraavaan rajaan asti.
    Kutsutaan vain, kun aktiivista vaihetta ei ole. Ennen ensimmäistä vaihetta ei kosketa."""
    lepo = entiteetti.get("lepotila")
    if not lepo:
        return None
    paattyneet = [v["loppu"] for v in entiteetti["vaiheet"] if _aika(v["loppu"]) <= nyt]
    if not paattyneet:
        return None
    raja = max(paattyneet, key=_aika)
    return {
        "id": f"{LEPO_ETULIITE}{raja}",
        "toimi": lepo["toimi"],
        "arvo": lepo["arvo"],
        "syy": "lepotila",
        "lepo": True,
    }


# --- Tilan luku ---


def lue_tila(hass: HomeAssistant, tila: State | None) -> dict[str, Any]:
    """Entiteetin todellinen tila kuittaukseen: {paalla, tavoite_c}. Tuntematon = None."""
    if tila is None or tila.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
        return {"paalla": None, "tavoite_c": None}
    tavoite = None
    if tila.domain == "climate":
        tavoite = celsiuksiksi(hass, tila.attributes.get(ATTR_TEMPERATURE))
        if tavoite is not None and not TAVOITE_RAJAT[0] <= tavoite <= TAVOITE_RAJAT[1]:
            tavoite = None
    return {"paalla": tila.state != STATE_OFF, "tavoite_c": tavoite}


def _vastaa(luettu: dict[str, Any], odotettu: dict[str, Any]) -> bool:
    if odotettu.get("paalla") is not None and luettu["paalla"] is not odotettu["paalla"]:
        return False
    tavoite = odotettu.get("tavoite_c")
    if tavoite is not None:
        return luettu["tavoite_c"] is not None and abs(luettu["tavoite_c"] - tavoite) <= TOLERANSSI_C
    return True


def _odotettu(toimi: str, tavoite_c: float | None) -> dict[str, Any]:
    if toimi == "paalle":
        return {"paalla": True, "tavoite_c": None}
    if toimi == "pois":
        return {"paalla": False, "tavoite_c": None}
    return {"paalla": None, "tavoite_c": tavoite_c}


class PaikallinenOhjaus:
    """Yhden siltatunnuksen (paikan) paikallinen aikatauluohjaus."""

    def __init__(self, hass: HomeAssistant, entry, palvelin: str, tunnus: str) -> None:
        self.hass = hass
        self._entry = entry
        self._palvelin = palvelin
        self._tunnus = tunnus
        self._store: Store = Store(hass, TALLENNE_VERSIO, f"{DOMAIN}.{entry.entry_id}.aikataulu")
        self._lukko = asyncio.Lock()
        self._jono_lukko = asyncio.Lock()

        self.aikataulu: dict[str, Any] | None = None
        self.viimeisin_haku: datetime | None = None
        self.varatila_kaytossa = False
        self.tunnus_kumottu = False
        self.aikataulu_versio: str | None = None  # viimeksi haetun aikataulun versio
        self._tila_versio: str | None = None  # tila-kyselyn viimeisin versio
        self.loki = Ohjausloki(hass)  # 0.10: ohjaustoimet Lokikirjaan ja diagnostiikkaan
        self._versiohaku = False
        self._kaynnissa = False
        self._varatila_tehty: set[str] = set()
        # entiteetti → {vaihe, ohitettu, odotettu?, aika}
        self._tila: dict[str, dict[str, Any]] = {}
        self._jono: list[dict[str, Any]] = []

        self._omat: deque[str] = deque(maxlen=OMAT_KONTEKSTIT_MAX)
        self._omat_joukko: set[str] = set()
        self._kuuntelijat: list[Callable[[], None]] = []
        self._peruttavat: list[Callable[[], None]] = []
        self._ajastin: Callable[[], None] | None = None
        self._seuranta: Callable[[], None] | None = None
        self._entiteetti_ajastin: Callable[[], None] | None = None
        self._lahetetyt_entiteetit: list[dict[str, Any]] | None = None
        self._liikaa_kirjattu = False
        self._pysaytetty = False
        # Anturit (v0.4): liitetyt aikataulusta (None = tuntematon), ilmoitetut entiteettilistasta.
        self.liitetyt_anturit: list[str] | None = None
        self.ilmoitetut_anturit: list[str] = []
        self.anturit = AnturiLukemat(self)
        # Vahdit (v0.7, Hub v5.57): paikallinen ohjaus anturin lukeman mukaan.
        self._vahti_lukko = asyncio.Lock()
        self._vahti_seuranta: Callable[[], None] | None = None
        self._vahti_ajastin: Callable[[], None] | None = None
        self._vahti_kirjattu: dict[str, Any] = {}  # entiteetti → viimeksi kirjattu päätös
        self._vahdit_edellinen: list[tuple[str, dict[str, Any]]] | None = None
        # Tilaraportti (v0.8, Hub v5.73): vahdin viimeisin päätös, joka johti toimeen:
        # entiteetti → {syy: ehto|hiljaa|kuiva, komennettu, tavoite (päällä?)}.
        self.vahti_viimeisin: dict[str, dict[str, Any]] = {}
        # Puhaltimet (v0.11, Hub v5.81): paikallinen kosteusohjaus. Vain muistissa.
        self._puhaltimet_edellinen: list[tuple[str, dict[str, Any]]] | None = None
        self._puhallin_historia: dict[str, deque[tuple[datetime, float]]] = {}  # anturi → lukemat
        self._puhallin_kaynnistetty: dict[str, datetime] = {}  # oma käynnistyshetki
        self._puhallin_tauko: dict[str, datetime] = {}  # max_kaynti-tauko tähän asti
        self._puhallin_komento: dict[str, bool] = {}  # oman viimeisimmän komennon tavoite (päällä?)
        self._puhallin_kirjattu: dict[str, Any] = {}
        # entiteetti → {haluttu, syy, lukema, komennettu, tavoite}; tilaraportti ja «Ohjaus»-anturi.
        self.puhallin_viimeisin: dict[str, dict[str, Any]] = {}
        self.tilat = TilaRaportti(self)

    @property
    def palvelin(self) -> str:
        return self._palvelin

    @property
    def tunnus(self) -> str:
        return self._tunnus

    # --- Elinkaari ---

    async def async_kaynnista(self) -> None:
        """Lataa tallennettu aikataulu. Ohjaus alkaa, kun HA on käynnistynyt."""
        await self._lataa()
        self._peruttavat.append(
            async_track_time_interval(self.hass, self._hakuvali, AIKATAULU_HAKUVALI)
        )
        self._peruttavat.append(async_at_started(self.hass, self._ha_kaynnissa))

    async def async_pysayta(self) -> None:
        self._pysaytetty = True
        for peru in self._peruttavat:
            peru()
        self._peruttavat.clear()
        self.anturit.pysayta()
        self.tilat.pysayta()
        for nimi in ("_ajastin", "_seuranta", "_entiteetti_ajastin", "_vahti_seuranta", "_vahti_ajastin"):
            peru = getattr(self, nimi)
            if peru:
                peru()
            setattr(self, nimi, None)
        await self._store.async_save(self._tallenne())

    async def _ha_kaynnissa(self, _hass: HomeAssistant) -> None:
        self._kaynnissa = True
        bus = self.hass.bus
        self._peruttavat.extend(
            [
                bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._entiteetit_muuttuivat),
                bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._entiteetit_muuttuivat),
                bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, self._entiteetit_muuttuivat),
                bus.async_listen(
                    EVENT_STATE_CHANGED,
                    self._entiteetit_muuttuivat,
                    event_filter=_lisatty_tai_poistettu,
                ),
            ]
        )
        self._tausta(self._aloitus(), "aloitus")
        if not self.tunnus_kumottu:
            self.anturit.kaynnista()
            self.tilat.kaynnista()

    async def _aloitus(self) -> None:
        # Ensin tallennettu aikataulu (toimii ilman Hubia), sitten haku ja entiteettilista.
        async with self._lukko:
            await self._kasittele(dt_util.utcnow(), kaynnistys=True)
        self._paivita_vahdit()  # tallennetun aikataulun vahdit heti, ilman Hubia
        await self.hae_ja_kasittele()
        await self.ilmoita_entiteetit()

    def _tausta(self, coro, nimi: str) -> None:
        if self._pysaytetty:
            coro.close()
            return
        self._entry.async_create_background_task(self.hass, coro, f"{DOMAIN}_{nimi}")

    # --- Näkymä (diagnostiikka-anturi) ---

    def kuuntele(self, kuuntelija: Callable[[], None]) -> Callable[[], None]:
        self._kuuntelijat.append(kuuntelija)

        def peru() -> None:
            if kuuntelija in self._kuuntelijat:
                self._kuuntelijat.remove(kuuntelija)

        return peru

    def _ilmoita(self) -> None:
        for kuuntelija in list(self._kuuntelijat):
            kuuntelija()

    @property
    def voimassa_asti(self) -> datetime | None:
        return _aika(self.aikataulu["voimassa_asti"]) if self.aikataulu else None

    @property
    def kuittauksia_jonossa(self) -> int:
        return len(self._jono)

    def attribuutit(self) -> dict[str, Any]:
        at = self.aikataulu
        vahdit = self.vahdit()
        return {
            "laadittu": at.get("laadittu") if at else None,
            "entiteetteja": len(at["entiteetit"]) if at else 0,
            "varatila_kaytossa": self.varatila_kaytossa,
            "viimeisin_haku": self.viimeisin_haku.isoformat() if self.viimeisin_haku else None,
            "kuittauksia_jonossa": len(self._jono),
            "aikataulu_versio": self.aikataulu_versio,
            # liitettyjen anturien määrä; None = ei tiedossa (lähetetään kaikista ilmoitetuista)
            "liitetyt_anturit": len(self.liitetyt_anturit) if self.liitetyt_anturit is not None else None,
            "tunnus_kumottu": self.tunnus_kumottu,
            # v0.7: käytössä olevat vahdit ja niistä ne, jotka vain kirjaavat (kuiva-ajo / ei ohjaa)
            "vahteja": len(vahdit),
            "vahdit_kuiva": sum(1 for _, v in vahdit if not self._vahti_komentaa(v)),
            # v0.11: paikallisesti ohjatut puhaltimet
            "puhaltimia": len(self.puhaltimet()),
            # v0.8: tilaraportti (viimeisimmän erän rivimäärä ja aika)
            "tiloja_raportoitu": self.tilat.raportoitu,
            "tilat_viimeksi": self.tilat.viimeisin_lahetys.isoformat() if self.tilat.viimeisin_lahetys else None,
        }

    def laitteet(self) -> dict[str, dict[str, Any]]:
        """0.10: jokainen ohjattava laite: mitä Varttivahti haluaa nyt ja miksi, todellinen tila,
        vastaako se pyyntöä ja viimeisin ohjaustoimi. Diagnostiikka-anturi «Ohjaus» ja diagnostiikka."""
        at = self.aikataulu
        if not at:
            return {}
        nyt = dt_util.utcnow()
        vahdin = vahti_entiteetit(at)
        puhaltimet = puhallin_entiteetit(at)
        tulos: dict[str, dict[str, Any]] = {}
        for e in at["entiteetit"]:
            eid = e["entiteetti"]
            if e.get("rooli") == "anturi":
                continue
            tila = self.hass.states.get(eid)
            t = self._tila.get(eid) or {}
            rivi: dict[str, Any] = {
                "rooli": e.get("rooli"),
                "tila": tila.state if tila else "puuttuu",
                "suojattu": e["suojattu"],
            }
            if eid in puhaltimet:
                rivi["ohjaa"] = "puhallin"
                rivi.update({k: v for k, v in (self.puhallin_viimeisin.get(eid) or {}).items()
                             if k in ("haluttu", "syy", "lukema", "komennettu")})
            elif eid in vahdin:
                rivi["ohjaa"] = "vahti"
                rivi.update({k: v for k, v in (self.vahti_viimeisin.get(eid) or {}).items() if k in ("syy", "komennettu", "tavoite")})
            else:
                v = aktiivinen_vaihe(e, nyt)
                rivi["ohjaa"] = "vaihe" if v else ("lepotila" if lepovaihe(e, nyt) else "ei_vaihetta")
                if v:
                    rivi.update({"haluttu": v["toimi"], "syy": v.get("syy"), "vaihe_loppuu": v["loppu"]})
                    if v.get("arvo") is not None:
                        rivi["arvo"] = v["arvo"]
                if t.get("ohitettu"):
                    rivi["kasinmuutos"] = True
                odotettu = t.get("odotettu")
                if odotettu is not None and tila is not None:
                    rivi["vastaa"] = _vastaa(lue_tila(self.hass, tila), odotettu)
            viim = self.loki.viimeisin.get(eid)
            if viim:
                rivi["viimeisin"] = {k: viim[k] for k in ("aika", "toimi", "syy", "ok", "virhe") if viim.get(k) is not None}
            tulos[eid] = rivi
        return tulos

    # --- Tallennus ---

    def _tallenne(self) -> dict[str, Any]:
        return {
            "aikataulu": self.aikataulu,
            "aikataulu_versio": self.aikataulu_versio,
            "liitetyt_anturit": self.liitetyt_anturit,
            "viimeisin_haku": self.viimeisin_haku.isoformat() if self.viimeisin_haku else None,
            "varatila_kaytossa": self.varatila_kaytossa,
            "varatila_tehty": sorted(self._varatila_tehty),
            "tila": self._tila,
            "jono": self._jono,
        }

    def _tallenna(self) -> None:
        self._store.async_delay_save(self._tallenne, 1)

    async def _lataa(self) -> None:
        data = await self._store.async_load()
        if not isinstance(data, dict):
            return
        at = data.get("aikataulu")
        self.aikataulu = at if isinstance(at, dict) and _aika(at.get("voimassa_asti")) else None
        self.aikataulu_versio = _versio(data.get("aikataulu_versio")) if self.aikataulu else None
        self.viimeisin_haku = _aika(data.get("viimeisin_haku"))
        anturit = data.get("liitetyt_anturit")
        self.liitetyt_anturit = (
            [x for x in anturit if isinstance(x, str)] if isinstance(anturit, list) and self.aikataulu else None
        )
        self.varatila_kaytossa = data.get("varatila_kaytossa") is True
        tehty = data.get("varatila_tehty")
        self._varatila_tehty = {x for x in tehty if isinstance(x, str)} if isinstance(tehty, list) else set()
        tila = data.get("tila")
        self._tila = {k: v for k, v in tila.items() if isinstance(v, dict)} if isinstance(tila, dict) else {}
        jono = data.get("jono")
        self._jono = [k for k in jono if isinstance(k, dict)] if isinstance(jono, list) else []
        if self.aikataulu:
            _LOGGER.info(
                "Tallennettu aikataulu ladattu: voimassa %s asti, %d entiteettiä, kuittauksia jonossa %d",
                self.aikataulu["voimassa_asti"], len(self.aikataulu["entiteetit"]), len(self._jono),
            )

    # --- Haku ---

    @callback
    def _hakuvali(self, _nyt: datetime) -> None:
        self._tausta(self._jaksollinen(), "aikataulu_haku")

    async def _jaksollinen(self) -> None:
        await self.hae_ja_kasittele()
        await self.ilmoita_entiteetit()

    @property
    def tunnettu_versio(self) -> str | None:
        """Pitkän kyselyn `odota`-arvo: Hubin viimeksi kertoma versio, muuten haetun aikataulun.
        Kumotulla tunnuksella tai ennen käynnistystä None (ei kyselyä)."""
        if self.tunnus_kumottu or not self._kaynnissa:
            return None
        return self._tila_versio or self.aikataulu_versio

    def tila_versio(self, arvo: Any) -> None:
        """Tila-kyselyn `aikataulu_versio` (Hub v5.34). Muuttunut versio haetaan heti."""
        versio = _versio(arvo)
        if versio is None or self.tunnus_kumottu:
            return
        self._tila_versio = versio
        if not self._kaynnissa or versio == self.aikataulu_versio or self._versiohaku:
            return  # käynnistyksessä aloitus hakee joka tapauksessa
        _LOGGER.info("Aikataulun versio muuttui (%s → %s); haetaan heti", self.aikataulu_versio, versio)
        self._versiohaku = True
        self._tausta(self._hae_versio(), "aikataulu_versio")

    async def _hae_versio(self) -> None:
        try:
            await self.hae_ja_kasittele()
        finally:
            self._versiohaku = False

    async def hae_ja_kasittele(self) -> None:
        """Hae aikataulu ja käsittele heti. 5xx/verkkovirheessä jatketaan tallennetulla
        `voimassa_asti`-hetkeen asti; 401 = tunnus kumottu → ohjaus loppuu (varatila)."""
        if self.tunnus_kumottu:
            return
        versio = self._tila_versio  # versio, jota tämä haku vastaa (kilpatilanne: ei uudempaa)
        try:
            # Hub v5.81: puhaltimen sääntö paikalliseen ohjaukseen vaiheiden sijaan.
            data = await hae(self.hass, self._palvelin, self._tunnus, POLKU_AIKATAULU, parametrit=dict(P.PARAMETRIT))
        except TunnusVirhe as err:
            if err.kumottu:
                await self.kumoa_tunnus("aikataulu")
                return
            uusi, virhe = None, "siltatunnus ei kelpaa"
        except VarttivahtiVirhe as err:
            uusi, virhe = None, str(err)
        else:
            uusi = tarkista_aikataulu(data)
            virhe = None if uusi else "aikataulu ei kelpaa"
            if uusi is not None:
                self.liitetyt_anturit = liitetyt_anturit(data)
            # Jos vastaus kertoo oman versionsa, se on tarkin; muuten tila-kyselyn versio.
            versio = _versio(data.get("aikataulu_versio")) or versio
        async with self._lukko:
            if self.tunnus_kumottu:
                return
            nyt = dt_util.utcnow()
            if uusi is not None:
                if versio is not None:
                    self.aikataulu_versio = versio
                self._ota_kayttoon(uusi, nyt)
            else:
                _LOGGER.warning(
                    "Aikataulun haku epäonnistui (%s); jatketaan tallennetulla aikataululla%s",
                    virhe,
                    f" (voimassa {self.aikataulu['voimassa_asti']} asti)" if self.aikataulu else "",
                )
            await self._kasittele(nyt)
        await self.laheta_jono()
        if uusi is not None and self._kaynnissa:
            # Hub v5.73: tilat kerran heti aikataulun haun jälkeen (muuttuneet; ensimmäisellä kaikki).
            self._tausta(self.tilat.laheta(), "tilat_haku")

    def _ota_kayttoon(self, uusi: dict[str, Any], nyt: datetime) -> None:
        vanha = self.aikataulu
        self.aikataulu = uusi
        self.viimeisin_haku = nyt
        if self.varatila_kaytossa and _aika(uusi["voimassa_asti"]) > nyt:
            _LOGGER.warning("Varatila päättyi: uusi aikataulu voimassa %s asti", uusi["voimassa_asti"])
            self.varatila_kaytossa = False
            self._varatila_tehty.clear()
            self._tila.clear()
        mukana = {e["entiteetti"] for e in uusi["entiteetit"]}
        for eid in list(self._tila):
            if eid not in mukana:
                del self._tila[eid]
        if vanha is None or vanha.get("laadittu") != uusi.get("laadittu"):
            _LOGGER.info(
                "Uusi aikataulu: laadittu %s, voimassa %s asti, %d entiteettiä, komennot %s, kuiva-ajo %s",
                uusi.get("laadittu"), uusi["voimassa_asti"], len(uusi["entiteetit"]),
                uusi["komennot"], uusi["kuiva_ajo"],
            )
        self._seuraa(mukana_ohjattavat(uusi))
        self._paivita_vahdit()  # uusi aikataulu (myös versiomuutos): vahtien kuuntelijat vaihdetaan
        self._tallenna()

    # --- Ajastus ---

    def _ajasta(self, nyt: datetime) -> None:
        if self._ajastin:
            self._ajastin()
            self._ajastin = None
        at = self.aikataulu
        if at is None or self._pysaytetty:
            return
        hetket = [_aika(at["voimassa_asti"])]
        paikalliset = paikalliset_entiteetit(at)
        for e in at["entiteetit"]:
            if e["suojattu"] or e["entiteetti"] in paikalliset:
                continue
            for v in e["vaiheet"]:
                hetket.append(_aika(v["alku"]))
                hetket.append(_aika(v["loppu"]))
        # Hub v5.41: käynnissä oleva ehdollinen vaihe tarkistetaan 5 min välein (huoneen lämpö muuttuu vaiheen aikana).
        if any(v.get("ehto") and _aika(v["alku"]) <= nyt < _aika(v["loppu"]) for e in at["entiteetit"] if not e["suojattu"] for v in e["vaiheet"]):
            hetket.append(nyt + timedelta(seconds=EHTO_TARKISTUS_S))
        tulevat = [h for h in hetket if h is not None and h > nyt]
        if tulevat:
            self._ajastin = async_track_point_in_utc_time(self.hass, self._ajastin_laukesi, min(tulevat))

    @callback
    def _ajastin_laukesi(self, nyt: datetime) -> None:
        self._ajastin = None
        asti = self.voimassa_asti
        if asti is not None and nyt >= asti:
            # Aikataulu loppui: yritä ensin hakea uusi, vasta sitten varatila.
            self._tausta(self.hae_ja_kasittele(), "aikataulu_loppui")
        else:
            self._tausta(self._kasittele_ja_kuittaa(), "aikataulu_vaihe")

    async def _kasittele_ja_kuittaa(self) -> None:
        async with self._lukko:
            await self._kasittele(dt_util.utcnow())
        await self.laheta_jono()

    # --- Käsittely ---

    async def _kasittele(self, nyt: datetime, kaynnistys: bool = False) -> None:
        """Sovella nyt voimassa olevat vaiheet. Kutsutaan lukon sisällä."""
        try:
            at = self.aikataulu
            if at is None or nyt >= _aika(at["voimassa_asti"]):
                await self._varatila(nyt)
                return
            if kaynnistys:
                self._seuraa(mukana_ohjattavat(at))
            tehtavat: list[tuple[dict[str, Any], dict[str, Any], bool]] = []
            vahdin = paikalliset_entiteetit(at)
            for e in at["entiteetit"]:
                if e["suojattu"] or e["entiteetti"] in vahdin:
                    continue  # suojattu, tai vahti / paikallinen puhallin ohjaa (voittaa vaiheet)
                vaihe = aktiivinen_vaihe(e, nyt)
                # Hub v5.41: huoneanturin ehto (jo lämmin / mukavuuslattia) arvioidaan paikallisesti.
                if vaihe is not None and ehto_tayttyy(self.hass, vaihe.get("ehto"), nyt) is False:
                    vaihe = ehtovaihe(e, vaihe)
                    if vaihe is None:
                        continue
                vaihe = vaihe or lepovaihe(e, nyt)
                if vaihe is None:
                    continue
                t = self._tila.get(e["entiteetti"])
                uudelleen = False
                if sama_vaihe(t, vaihe):
                    if not kaynnistys or t.get("ohitettu") or "odotettu" not in t:
                        continue
                    uudelleen = True  # käynnistys: palautetaan vaihe, ei kuitata toista kertaa
                tehtavat.append((e, vaihe, uudelleen))
            if tehtavat:
                await self._suorita(tehtavat, at, nyt)
        except Exception:  # noqa: BLE001 – ajastin ei saa kuolla yhden virheen takia
            _LOGGER.exception("Aikataulun käsittely epäonnistui")
        finally:
            self._ajasta(nyt)
            self._tallenna()
            self._ilmoita()

    async def _suorita(
        self, tehtavat: list[tuple[dict[str, Any], dict[str, Any], bool]], at: dict[str, Any], nyt: datetime
    ) -> None:
        if not at["komennot"]:
            for e, v, _ in tehtavat:
                _LOGGER.info(
                    "Komennot pois päältä: %s → %s%s jätetään suorittamatta (%s)",
                    e["entiteetti"], v["toimi"], _arvo_teksti(v), _nimi(v),
                )
                self._tila[e["entiteetti"]] = {"vaihe": v["id"], "avain": vaiheen_avain(v), "ohitettu": False, "aika": nyt.isoformat()}
            return
        kuittaukset: list[dict[str, Any]] = []
        odotettavat: list[tuple[str, dict[str, Any], bool, dict[str, Any], bool]] = []
        for e, v, uudelleen in tehtavat:
            eid = e["entiteetti"]
            tavoite = self._rajaa(eid, v["arvo"], e["rajat"]) if v["toimi"] == "aseta_c" else None
            lepo = v.get("lepo") is True
            if at["kuiva_ajo"]:
                _LOGGER.info(
                    "Kuiva-ajo: %s → %s%s (%s, syy %s) – ei suoriteta",
                    eid, v["toimi"], _arvo_teksti(v, tavoite), _nimi(v), v.get("syy"),
                )
                self._tila[eid] = {"vaihe": v["id"], "avain": vaiheen_avain(v), "ohitettu": False, "aika": nyt.isoformat()}
                self.loki.kirjaa(eid, v["toimi"], "kuiva_ajo", v.get("syy"), ok=None, arvo=tavoite, vaihe=v["id"])
                if not uudelleen and not lepo:
                    kuittaukset.append(
                        _kuittaus(v["id"], True, lue_tila(self.hass, self.hass.states.get(eid)), nyt, kuiva=True)
                    )
                continue
            odotettu = _odotettu(v["toimi"], tavoite)
            self._tila[eid] = {"vaihe": v["id"], "avain": vaiheen_avain(v), "ohitettu": False, "odotettu": odotettu, "aika": nyt.isoformat()}
            ok = True
            try:
                # 0.11.2 (katselmointi d): yksi jumiutunut laite (esim. Zigbee offline, palvelu ei vastaa) ei saa pitää
                # lukkoa eikä estää muiden vaiheiden ajoa: aikaraja → ok false ja seuraava laite.
                await asyncio.wait_for(self._ohjaa(eid, v["toimi"], tavoite), KUTSU_AIKARAJA_S)
                _LOGGER.info(
                    "%s: %s → %s%s (syy %s)%s",
                    _nimi(v).capitalize(), eid, v["toimi"], _arvo_teksti(v, tavoite), v.get("syy"),
                    " (palautettu käynnistyksessä)" if uudelleen else "",
                )
            except Exception as err:  # noqa: BLE001 – mikä tahansa palveluvirhe = ok: false
                ok = False
                _LOGGER.warning("%s (%s) epäonnistui: %s", _nimi(v).capitalize(), eid, err)
                self.loki.kirjaa(eid, v["toimi"], "lepotila" if lepo else "vaihe", v.get("syy"), ok=False,
                                 virhe=str(err), arvo=tavoite, vaihe=v["id"])
            else:
                self.loki.kirjaa(eid, v["toimi"], "lepotila" if lepo else "vaihe", v.get("syy") or ("lepotila" if lepo else None),
                                 arvo=tavoite, vaihe=v["id"])
            if lepo:
                continue  # lepotilaa ei kuitata (ei vaihetunnusta), vain kirjataan
            odotettavat.append((eid, v, ok, odotettu, uudelleen))

        luetut = await asyncio.gather(
            *(self._odota(eid, odotettu) if ok else self._lue(eid) for eid, _, ok, odotettu, _ in odotettavat)
        )
        for (_, v, ok, _, uudelleen), luettu in zip(odotettavat, luetut, strict=True):
            if not uudelleen:
                kuittaukset.append(_kuittaus(v["id"], ok, luettu, nyt))
        self._jonoon(kuittaukset, nyt)

    async def _lue(self, eid: str) -> dict[str, Any]:
        return lue_tila(self.hass, self.hass.states.get(eid))

    async def _odota(self, eid: str, odotettu: dict[str, Any], aikaraja_s: float | None = None) -> dict[str, Any]:
        """Odota, että laite raportoi pyydetyn tilan; palauta LUETTU tila."""
        raja = ODOTUS_S if aikaraja_s is None else aikaraja_s
        odotettu_s = 0.0
        while True:
            luettu = lue_tila(self.hass, self.hass.states.get(eid))
            if _vastaa(luettu, odotettu) or odotettu_s >= raja:
                return luettu
            await asyncio.sleep(ODOTUS_VALI_S)
            odotettu_s += ODOTUS_VALI_S

    def _rajaa(self, eid: str, arvo: float, rajat: tuple[float | None, float | None] | None) -> float:
        """Tavoite rajoihin: Hubin rajat (min_c..max_c) ja laitteen oma min_temp..max_temp."""
        tavoite = arvo
        ala, yla = rajat if rajat else (None, None)
        tila = self.hass.states.get(eid)
        if tila is not None:
            laite_ala = celsiuksiksi(self.hass, tila.attributes.get(ATTR_MIN))
            laite_yla = celsiuksiksi(self.hass, tila.attributes.get(ATTR_MAX))
            ala = laite_ala if ala is None else (ala if laite_ala is None else max(ala, laite_ala))
            yla = laite_yla if yla is None else (yla if laite_yla is None else min(yla, laite_yla))
        if ala is not None:
            tavoite = max(tavoite, ala)
        if yla is not None:
            tavoite = min(tavoite, yla)
        if tavoite != arvo:
            _LOGGER.info("%s: tavoite %.1f °C rajattu arvoon %.1f °C", eid, arvo, tavoite)
        return tavoite

    def _konteksti(self) -> Context:
        konteksti = Context()
        if len(self._omat) == self._omat.maxlen:
            self._omat_joukko.discard(self._omat[0])
        self._omat.append(konteksti.id)
        self._omat_joukko.add(konteksti.id)
        return konteksti

    async def _kutsu(self, verkkotunnus: str, palvelu: str, eid: str, **data: Any) -> None:
        async with asyncio.timeout(PALVELU_AIKARAJA_S):
            await self.hass.services.async_call(
                verkkotunnus,
                palvelu,
                {ATTR_ENTITY_ID: eid, **data},
                blocking=True,
                context=self._konteksti(),
            )

    async def _ohjaa(self, eid: str, toimi: str, tavoite_c: float | None) -> None:
        tila = self.hass.states.get(eid)
        if tila is None or tila.state == STATE_UNAVAILABLE:
            raise OhjausVirhe("entiteetti ei ole saatavilla")
        verkkotunnus = tila.domain
        if verkkotunnus in ("light", "switch"):
            if toimi == "aseta_c":
                raise OhjausVirhe("lämpötilaa ei voi asettaa")
            await self._kutsu(verkkotunnus, "turn_on" if toimi == "paalle" else "turn_off", eid)
            return
        if verkkotunnus != "climate":
            raise OhjausVirhe("tuntematon entiteettilaji")
        ominaisuudet = tila.attributes.get(ATTR_SUPPORTED_FEATURES)
        ominaisuudet = ominaisuudet if isinstance(ominaisuudet, int) else 0
        tilat = tila.attributes.get(ATTR_HVAC_TILAT)
        tilat = [t for t in tilat if isinstance(t, str)] if isinstance(tilat, list) else []
        if toimi == "paalle":
            if tila.state != STATE_OFF:
                return  # jo päällä: käyttäjän toimintatila säilyy
            if ominaisuudet & OMINAISUUS_PAALLE:
                await self._kutsu("climate", "turn_on", eid)
            elif HVAC_LAMMITYS in tilat:
                await self._kutsu("climate", "set_hvac_mode", eid, hvac_mode=HVAC_LAMMITYS)
            else:
                raise OhjausVirhe("termostaatti ei tue päälle kytkentää")
        elif toimi == "pois":
            if tila.state == STATE_OFF:
                return
            if ominaisuudet & OMINAISUUS_POIS:
                await self._kutsu("climate", "turn_off", eid)
            elif STATE_OFF in tilat:
                await self._kutsu("climate", "set_hvac_mode", eid, hvac_mode=STATE_OFF)
            else:
                raise OhjausVirhe("termostaatti ei tue pois kytkentää")
        else:
            if not ominaisuudet & OMINAISUUS_TAVOITE or tavoite_c is None:
                raise OhjausVirhe("termostaatti ei tue tavoitelämpötilaa")
            await self._kutsu(
                "climate", "set_temperature", eid, temperature=jarjestelman_yksikkoon(self.hass, tavoite_c)
            )

    # --- Varatila ---

    async def _varatila(self, nyt: datetime, kumottu: bool = False) -> None:
        at = self.aikataulu
        if at is None:
            return  # ei aikataulua koskaan: ei tietoa varatilasta, ei ohjata
        if not self.varatila_kaytossa or kumottu:
            self.varatila_kaytossa = True
            self._tila.clear()
            if not kumottu:
                _LOGGER.warning(
                    "Varatila: aikataulu päättyi %s eikä uutta saatu; termostaatit käyttäjän "
                    "normaaliin lämpöön, muut Home Assistantin omaan ohjaukseen",
                    at["voimassa_asti"],
                )
        vahdin = paikalliset_entiteetit(at)
        for e in at["entiteetit"]:
            eid = e["entiteetti"]
            if e["suojattu"] or eid in self._varatila_tehty or eid in vahdin:
                continue  # vahti ja paikallinen puhallin jatkavat omaa ohjaustaan myös varatilassa
            self._varatila_tehty.add(eid)
            vt = e["varatila"]
            if vt["tyyppi"] != "normaali" or vt["arvo"] is None or not eid.startswith("climate."):
                _LOGGER.info("Varatila: %s jää Home Assistantin omaan ohjaukseen", eid)
                continue
            tavoite = self._rajaa(eid, vt["arvo"], e["rajat"])
            if not at["komennot"] or at["kuiva_ajo"]:
                _LOGGER.info(
                    "Varatila (%s): %s → %.1f °C jätetään suorittamatta",
                    "kuiva-ajo" if at["kuiva_ajo"] else "komennot pois päältä", eid, tavoite,
                )
                continue
            try:
                await self._ohjaa(eid, "aseta_c", tavoite)
                _LOGGER.info("Varatila: %s → %.1f °C (käyttäjän normaali)", eid, tavoite)
                self.loki.kirjaa(eid, "aseta_c", "varatila", "varatila", arvo=tavoite)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Varatila: %s epäonnistui: %s", eid, err)
                self.loki.kirjaa(eid, "aseta_c", "varatila", "varatila", ok=False, virhe=str(err), arvo=tavoite)

    # --- Kumottu tunnus (401) ---

    def tunnus_kumottu_taustalla(self) -> None:
        """Koordinaattorin tila-kysely sai 401."""
        if not self.tunnus_kumottu:
            self._tausta(self.kumoa_tunnus("tila"), "tunnus_kumottu")

    async def kumoa_tunnus(self, kutsu: str) -> None:
        """Hub v5.34: 401 = tunnus kumottu. Paikallinen ohjaus loppuu heti: varatila
        (normaali → termostaatit kerran käyttäjän normaaliin, ha_oma → ei mitään),
        tallennettu aikataulu ja kuittausjono tyhjennetään. Uusi tunnus = integraation
        uudelleentunnistus, joka lataa integraation alusta."""
        async with self._lukko:
            if self.tunnus_kumottu:
                return
            self.tunnus_kumottu = True
            _LOGGER.error(
                "Varttivahti vastasi 401 (%s): siltatunnus on kumottu. Paikallinen ohjaus "
                "lopetetaan heti ja siirrytään varatilaan; tallennettu aikataulu poistetaan. "
                "Jatka luomalla sovelluksessa uusi siltatunnus ja tunnistautumalla uudelleen.",
                kutsu,
            )
            for nimi in ("_ajastin", "_seuranta", "_vahti_seuranta", "_vahti_ajastin"):
                peru = getattr(self, nimi)
                if peru:
                    peru()
                setattr(self, nimi, None)
            try:
                await self._varatila(dt_util.utcnow(), kumottu=True)
            except Exception:  # noqa: BLE001 – aikataulu poistetaan joka tapauksessa
                _LOGGER.exception("Varatila kumotun tunnuksen jälkeen epäonnistui")
            self.aikataulu = None
            self.aikataulu_versio = None
            self._tila_versio = None
            self._tila.clear()
            self._varatila_tehty.clear()
            self._vahti_kirjattu.clear()
            self._vahdit_edellinen = None
            if self._jono:
                _LOGGER.warning("Kuittausjonosta poistettiin %d kuittausta (tunnus kumottu)", len(self._jono))
            self._jono.clear()
            self.liitetyt_anturit = None
            self.anturit.pysayta()
            self.anturit.tyhjenna()
            self.tilat.pysayta()
            self.tilat.tyhjenna()
            self.vahti_viimeisin.clear()
            self._puhaltimet_edellinen = None
            for muisti in (self._puhallin_historia, self._puhallin_kaynnistetty, self._puhallin_tauko,
                           self._puhallin_komento, self._puhallin_kirjattu, self.puhallin_viimeisin):
                muisti.clear()
            self._tallenna()
            self._ilmoita()

    # --- Vahdit (v0.7, Hub v5.57) ---

    def vahdit(self) -> list[tuple[str, dict[str, Any]]]:
        """Käytössä olevat, kelvolliset vahdit (entiteetti, vahti); sama entiteetti kerran.
        Vahdit jatkavat tallennetulla aikataululla myös `voimassa_asti`-hetken jälkeen
        (paikallinen turva, ei hintatietoa); kumottu tunnus lopettaa ne."""
        at = self.aikataulu
        if not at or self.tunnus_kumottu:
            return []
        tulos: dict[str, dict[str, Any]] = {}
        for e in at["entiteetit"]:
            v = e.get("vahti")
            if v and v["kaytossa"] and e["entiteetti"] not in tulos:
                tulos[e["entiteetti"]] = v
        return list(tulos.items())

    def _vahti_komentaa(self, vahti: dict[str, Any]) -> bool:
        """Komento vain, kun ohjaa on true, kuiva_ajo ei ole true, rivi ei ole nimenomaan
        suojattu ja aikataulun hätäkatkaisin (`komennot`) sallii. Muuten vain loki «tekisi»."""
        at = self.aikataulu
        return bool(
            at and at["komennot"] and vahti["ohjaa"] and not vahti["kuiva_ajo"] and not vahti["suojattu"]
        )

    def _paivita_vahdit(self) -> None:
        """Vaihda vahtien kuuntelijat nykyisen aikataulun mukaisiksi ja arvioi heti."""
        for nimi in ("_vahti_seuranta", "_vahti_ajastin"):
            peru = getattr(self, nimi)
            if peru:
                peru()
            setattr(self, nimi, None)
        if self._pysaytetty or self.tunnus_kumottu:
            return
        at = self.aikataulu
        if at:
            for e in at["entiteetit"]:
                if e.get("rooli") == VAHTI_ROOLI and not e.get("vahti"):
                    _LOGGER.warning("Vahti %s: asetukset eivät kelpaa; entiteettiä ei ohjata", e["entiteetti"])
                if e.get("rooli") == P.PUHALLIN_ROOLI and not e.get("puhallin") and e.get("puhallin_syy"):
                    _LOGGER.debug("Puhallin %s ohjataan vaiheilla (Hub: %s)", e["entiteetti"], e["puhallin_syy"])
        vahdit = self.vahdit()
        if vahdit != self._vahdit_edellinen:
            self._vahdit_edellinen = vahdit
            mukana = {eid for eid, _ in vahdit}
            for eid in list(self._vahti_kirjattu):
                if eid not in mukana:
                    del self._vahti_kirjattu[eid]
            for eid in list(self.vahti_viimeisin):
                if eid not in mukana:
                    del self.vahti_viimeisin[eid]
            if vahdit:
                _LOGGER.info(
                    "Vahdit: %d käytössä (%s)",
                    len(vahdit),
                    ", ".join(
                        f"{v['nimi'] or v['id'] or eid}: {eid} ← {v['anturi']}, "
                        f"{'ohjaa' if self._vahti_komentaa(v) else 'kuiva-ajo'}"
                        for eid, v in vahdit
                    ),
                )
        puhaltimet = self.puhaltimet()
        if puhaltimet != self._puhaltimet_edellinen:
            self._puhaltimet_edellinen = puhaltimet
            mukana = {eid for eid, _ in puhaltimet}
            for muisti in (self._puhallin_kaynnistetty, self._puhallin_tauko, self._puhallin_komento,
                           self._puhallin_kirjattu, self.puhallin_viimeisin):
                for eid in list(muisti):
                    if eid not in mukana:
                        del muisti[eid]
            kaytossa = {p["anturi"] for _, p in puhaltimet}
            for anturi in list(self._puhallin_historia):
                if anturi not in kaytossa:
                    del self._puhallin_historia[anturi]
            if puhaltimet:
                _LOGGER.info(
                    "Puhaltimet paikallisesti: %d (%s)",
                    len(puhaltimet),
                    ", ".join(
                        f"{eid} ← {p['anturi']}, {'ohjaa' if self._vahti_komentaa(p) else 'kuiva-ajo'}"
                        for eid, p in puhaltimet
                    ),
                )
        if not vahdit and not puhaltimet:
            return
        anturit = sorted(
            {v["anturi"] for _, v in vahdit}
            | {p["anturi"] for _, p in puhaltimet}
            | {p["anturi_lampo"] for _, p in puhaltimet if p["anturi_lampo"]}
        )
        self._vahti_seuranta = async_track_state_change_event(self.hass, anturit, self._vahti_anturi_muuttui)
        self._vahti_ajastin = async_track_time_interval(self.hass, self._vahti_vali, VAHTI_TARKISTUS)
        if self._kaynnissa:
            self._tausta(self.arvioi_vahdit(), "vahdit")

    @callback
    def _vahti_anturi_muuttui(self, _event: Event) -> None:
        self._tausta(self.arvioi_vahdit(), "vahti_anturi")

    @callback
    def _vahti_vali(self, _nyt: datetime) -> None:
        self._tausta(self.arvioi_vahdit(), "vahti_vali")

    async def arvioi_vahdit(self) -> None:
        """Arvioi kaikki vahdit nyt. Ei ennen kuin HA on käynnistynyt (anturit latautumatta)."""
        if not self._kaynnissa or self._pysaytetty or self.tunnus_kumottu:
            return
        async with self._vahti_lukko:
            nyt = dt_util.utcnow()
            for eid, vahti in self.vahdit():
                try:
                    await self._arvioi_vahti(eid, vahti, nyt)
                except Exception:  # noqa: BLE001 – yksi vahti ei saa kaataa muita
                    _LOGGER.exception("Vahdin %s arviointi epäonnistui", eid)
            komennettu = False
            for eid, puhallin in self.puhaltimet():
                try:
                    komennettu = await self._arvioi_puhallin(eid, puhallin, nyt) or komennettu
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Puhaltimen %s arviointi epäonnistui", eid)
        if komennettu:
            # Hub v5.81: tilaraportti heti komennon jälkeen (Hub luopuu paikallisesta, jos raportti vanhenee).
            self._tausta(self.tilat.laheta(), "tilat_puhallin")
            self._ilmoita()

    async def _arvioi_vahti(self, eid: str, vahti: dict[str, Any], nyt: datetime) -> None:
        paatos = vahti_paatos(self.hass, vahti, eid, nyt)
        toimi = paatos["toimi"]
        nimi = vahti["nimi"] or vahti["id"] or eid
        syyt = ", ".join(vahti["syyt"]) or "-"
        komentaa = self._vahti_komentaa(vahti)
        # Kirjataan kerran tilamuutosta kohden: sama päätös samalla laitteen tilalla ei toistu.
        avain = (toimi, paatos["paalla"], komentaa)
        uusi = self._vahti_kirjattu.get(eid) != avain
        self._vahti_kirjattu[eid] = avain
        if toimi is None:
            if uusi:
                _LOGGER.debug("Vahti %s (%s): ei komentoa (%s)", nimi, eid, paatos["syy"])
            return
        if not komentaa:
            self.vahti_viimeisin[eid] = {"syy": SYY_KUIVA, "komennettu": False, "tavoite": toimi == "paalle"}
            if uusi:
                _LOGGER.info(
                    "Vahti %s (%s): tekisi: %s → %s (%s; %s; syyt: %s) – ei suoriteta",
                    nimi, eid, eid, toimi, paatos["syy"],
                    "komennot pois päältä" if not (self.aikataulu or {}).get("komennot")
                    else "kuiva-ajo" if vahti["kuiva_ajo"] or not vahti["ohjaa"] else "suojattu",
                    syyt,
                )
            return
        try:
            await self._vahti_ohjaa(eid, toimi)
        except Exception as err:  # noqa: BLE001
            if uusi:
                _LOGGER.warning("Vahti %s (%s): %s epäonnistui: %s", nimi, eid, toimi, err)
                self.loki.kirjaa(eid, toimi, "vahti", "vahti", ok=False, virhe=str(err))
            return
        # Onnistunut komento: seuraava kirjaus sallitaan heti, kun tilanne muuttuu.
        self._vahti_kirjattu.pop(eid, None)
        self.vahti_viimeisin[eid] = {
            "syy": SYY_HILJAA if paatos.get("hiljaa") else SYY_EHTO, "komennettu": True, "tavoite": toimi == "paalle",
        }
        _LOGGER.info("Vahti %s: %s → %s (%s; syyt: %s)", nimi, eid, toimi, paatos["syy"], syyt)
        self.loki.kirjaa(eid, toimi, "vahti", "vahti")

    # --- Puhaltimet (v0.11, Hub v5.81) ---

    def puhaltimet(self) -> list[tuple[str, dict[str, Any]]]:
        """Paikallisesti ohjattavat puhaltimet (entiteetti, sääntö); sama entiteetti kerran. Jatkavat
        tallennetulla säännöllä myös `voimassa_asti`-hetken jälkeen (kuten vahdit); kumottu tunnus lopettaa."""
        at = self.aikataulu
        if not at or self.tunnus_kumottu:
            return []
        tulos: dict[str, dict[str, Any]] = {}
        for e in at["entiteetit"]:
            p = e.get("puhallin")
            if p and e["entiteetti"] not in tulos:
                tulos[e["entiteetti"]] = p
        return list(tulos.items())

    def _puhallin_lukemat(self, p: dict[str, Any], nyt: datetime) -> tuple[float | None, float | None, list[tuple[datetime, float]]]:
        """Kosteus, lämpö ja kosteuden lukemahistoria (nousu-ikkuna). Uusi lukema lisätään historiaan."""
        lukema, aika = P.lue_lukema(self.hass, p["anturi"], p["hiljaa_min"], nyt)
        lampo, _ = P.lue_lukema(self.hass, p["anturi_lampo"], p["hiljaa_min"], nyt, lampo=True)
        historia = self._puhallin_historia.setdefault(p["anturi"], deque(maxlen=P.HISTORIA_MAX))
        ikkuna = max(
            (x["rajat"]["nousu_ikkuna_min"] for _, x in self.puhaltimet() if x["anturi"] == p["anturi"]),
            default=p["rajat"]["nousu_ikkuna_min"],
        )
        raja = nyt - timedelta(minutes=ikkuna)
        while historia and historia[0][0] < raja:
            historia.popleft()
        aiemmat = list(historia)
        if lukema is not None and aika is not None and (not historia or historia[-1][0] != aika):
            historia.append((aika, lukema))
        return lukema, lampo, aiemmat

    async def _arvioi_puhallin(self, eid: str, p: dict[str, Any], nyt: datetime) -> bool:
        """Arvioi yksi puhallin. True = komento lähetettiin onnistuneesti."""
        lukema, lampo, historia = self._puhallin_lukemat(p, nyt)
        laite = self.hass.states.get(eid)
        paalla = None
        if laite is not None and laite.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN, "", None):
            paalla = laite.state != STATE_OFF
        kesto_min = 0.0
        if paalla is False:
            self._puhallin_kaynnistetty.pop(eid, None)
        elif paalla:
            alku = self._puhallin_kaynnistetty.get(eid) or laite.last_changed
            kesto_min = max(0.0, (nyt - alku).total_seconds() / 60)
        tauko = self._puhallin_tauko.get(eid)
        if tauko is not None and nyt >= tauko:
            self._puhallin_tauko.pop(eid, None)
            tauko = None
        paatos = P.paatos(p, nyt, paalla, lukema, lampo, historia, kesto_min, tauko)
        toimi, syy = paatos["toimi"], paatos["syy"]
        edellinen = self.puhallin_viimeisin.get(eid) or {}
        self.puhallin_viimeisin[eid] = {
            "haluttu": paatos["haluttu"],
            # Laite ei saatavilla: säilytetään edellinen syy (raportti ei arvaa uutta).
            "syy": syy if syy is not None else edellinen.get("syy"),
            "lukema": lukema,
            "komennettu": eid in self._puhallin_komento,
            "tavoite": self._puhallin_komento.get(eid),
        }
        komentaa = self._vahti_komentaa(p)
        avain = (toimi, syy, paalla, komentaa)
        uusi = self._puhallin_kirjattu.get(eid) != avain
        self._puhallin_kirjattu[eid] = avain
        if toimi is None:
            if uusi:
                _LOGGER.debug("Puhallin %s: ei komentoa (%s, kosteus %s)", eid, syy, lukema)
            return False
        if not komentaa:
            if uusi:
                _LOGGER.info(
                    "Puhallin %s: tekisi: %s (syy %s, kosteus %s) – ei suoriteta (%s)",
                    eid, toimi, syy, lukema,
                    "komennot pois päältä" if not (self.aikataulu or {}).get("komennot")
                    else "kuiva-ajo" if p["kuiva_ajo"] or not p["ohjaa"] else "suojattu",
                )
            return False
        try:
            await self._vahti_ohjaa(eid, toimi)
        except Exception as err:  # noqa: BLE001
            if uusi:
                _LOGGER.warning("Puhallin %s: %s epäonnistui (syy %s): %s", eid, toimi, syy, err)
                self.loki.kirjaa(eid, toimi, "puhallin", syy, ok=False, virhe=str(err))
            return False
        self._puhallin_kirjattu.pop(eid, None)
        self._puhallin_komento[eid] = toimi == "paalle"
        if toimi == "paalle":
            self._puhallin_kaynnistetty[eid] = nyt
        else:
            self._puhallin_kaynnistetty.pop(eid, None)
            if syy == P.SYY_MAX_TAUKO:
                self._puhallin_tauko[eid] = nyt + timedelta(minutes=p["rajat"]["max_tauko_min"])
        self.puhallin_viimeisin[eid].update({"komennettu": True, "tavoite": toimi == "paalle"})
        _LOGGER.info("Puhallin %s → %s (syy %s, kosteus %s)", eid, toimi, syy, lukema)
        self.loki.kirjaa(eid, toimi, "puhallin", syy)
        return True

    async def _vahti_ohjaa(self, eid: str, toimi: str) -> None:
        """turn_on/turn_off entiteetin domainin mukaan (light, switch; termostaatti kuten
        vaiheissa; muut homeassistant-palvelulla). Oma konteksti: ei käsinmuutos."""
        verkkotunnus = eid.split(".", 1)[0]
        if verkkotunnus == "climate":
            await self._ohjaa(eid, toimi, None)
            return
        palvelu = "turn_on" if toimi == "paalle" else "turn_off"
        await self._kutsu(verkkotunnus if verkkotunnus in ("light", "switch") else "homeassistant", palvelu, eid)

    # --- Käsinmuutoksen tunnistus ---

    def _seuraa(self, entiteetit: list[str]) -> None:
        if self._seuranta:
            self._seuranta()
            self._seuranta = None
        if entiteetit and not self._pysaytetty:
            self._seuranta = async_track_state_change_event(self.hass, entiteetit, self._tilamuutos)

    @callback
    def _tilamuutos(self, event: Event) -> None:
        eid = event.data.get("entity_id")
        uusi: State | None = event.data.get("new_state")
        vanha: State | None = event.data.get("old_state")
        t = self._tila.get(eid)
        if not t or t.get("ohitettu") or "odotettu" not in t or uusi is None:
            return
        if uusi.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        if vanha is None or vanha.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            # 0.9: laite palasi (esim. Zigbee-verkko takaisin). Ei käsinmuutos: vaihe sovelletaan uudelleen,
            # koska komento ei mennyt perille, kun laite ei ollut saatavilla.
            if not _vastaa(lue_tila(self.hass, uusi), t["odotettu"]):
                _LOGGER.info("%s palasi saataville; voimassa oleva vaihe sovelletaan uudelleen", eid)
                self.loki.kirjaa(eid, "palasi", "palasi", vaihe=t.get("vaihe"))
                self._tila.pop(eid, None)
                self._tausta(self._kasittele_ja_kuittaa(), "laite_palasi")
            return
        konteksti = uusi.context
        if konteksti.id in self._omat_joukko or (konteksti.parent_id and konteksti.parent_id in self._omat_joukko):
            return
        sovellettu = _aika(t.get("aika"))
        if sovellettu is not None and (dt_util.utcnow() - sovellettu).total_seconds() < OMA_ARMONAIKA_S:
            return  # laitteen viivästynyt raportti omasta kutsusta
        luettu = lue_tila(self.hass, uusi)
        if vanha is not None and lue_tila(self.hass, vanha) == luettu:
            return  # muuttui vain jokin muu attribuutti (esim. nykylämpö)
        if _vastaa(luettu, t["odotettu"]):
            return
        t["ohitettu"] = True
        self.loki.kirjaa(eid, "kasinmuutos", "kasinmuutos", ok=None, vaihe=t.get("vaihe"))
        _LOGGER.info(
            "Käsinmuutos: %s (%s) – ei ohjata ennen seuraavaa vaihetta tai lepotilan rajaa (%s)",
            eid, luettu, t.get("vaihe"),
        )
        self._tallenna()

    # --- Kuittaukset ---

    def _jonoon(self, kuittaukset: list[dict[str, Any]], nyt: datetime) -> None:
        if not kuittaukset:
            return
        self._jono.extend(kuittaukset)
        raja = (nyt - KUITTAUS_IKA_MAX).isoformat()
        ennen = len(self._jono)
        self._jono = [k for k in self._jono if not (isinstance(k.get("aika"), str) and k["aika"] < raja)]
        if len(self._jono) > KUITTAUS_JONO_MAX:
            del self._jono[: len(self._jono) - KUITTAUS_JONO_MAX]
        if len(self._jono) < ennen:
            _LOGGER.warning("Kuittausjonosta poistettiin %d vanhinta kuittausta", ennen - len(self._jono))

    async def laheta_jono(self) -> None:
        """Lähetä jonossa olevat kuittaukset erissä (enintään 500).

        Hub v5.34 vastaa riveittäin {ok, vaiheet: [{id, tila}]}: jonosta poistetaan kaikki
        paitsi `ohitettu`, jotka lähetetään uudelleen seuraavalla kierroksella. HTTP 400 =
        virheellinen runko → erä pudotetaan. 5xx/verkkovirhe → jäävät jonoon. 401 → kumottu.
        """
        kumottu = False
        async with self._jono_lukko:
            for _ in range(4):  # raja 20 / min tunnusta kohden: korkeintaan 4 erää kerralla
                if not self._jono or self.tunnus_kumottu:
                    break
                era = self._jono[:KUITTAUS_ERA]
                try:
                    vastaus = await laheta(
                        self.hass, self._palvelin, self._tunnus, POLKU_KUITTAUS, {"vaiheet": era}
                    )
                except TunnusVirhe as err:
                    kumottu = err.kumottu
                    if not kumottu:
                        _LOGGER.debug("Kuittausten lähetys epäonnistui (%s), jonossa %d", err, len(self._jono))
                    break
                except VarttivahtiVirhe as err:
                    if err.status == 400:
                        del self._jono[: len(era)]
                        _LOGGER.warning(
                            "Varttivahti hylkäsi kuittauserän (400, virheellinen runko): %d kuittausta "
                            "poistettiin jonosta", len(era),
                        )
                        self._tallenna()
                        self._ilmoita()
                        continue
                    _LOGGER.debug("Kuittausten lähetys epäonnistui (%s), jonossa %d", err, len(self._jono))
                    break
                rivit = [x for x in vastaus.get("vaiheet") or [] if isinstance(x, dict)]
                ohitetut = {x.get("id") for x in rivit if x.get("tila") == "ohitettu"}
                uudelleen = [k for k in era if k.get("id") in ohitetut]
                self._jono = uudelleen + self._jono[len(era):]
                tilat = Counter(str(x.get("tila")) for x in rivit)
                _LOGGER.info(
                    "Kuitattu %d vaihetta, Varttivahti: %s%s", len(era) - len(uudelleen), dict(tilat),
                    f"; {len(uudelleen)} ohitettua lähetetään uudelleen" if uudelleen else "",
                )
                self._tallenna()
                self._ilmoita()
                if uudelleen:
                    break  # ohitetut uudelleen vasta seuraavalla kierroksella
        if kumottu:
            await self.kumoa_tunnus("kuittaus")

    # --- Entiteettilista ---

    @callback
    def _entiteetit_muuttuivat(self, _event: Event | None = None) -> None:
        if self._entiteetti_ajastin:
            self._entiteetti_ajastin()
        self._entiteetti_ajastin = async_call_later(self.hass, ENTITEETIT_VIIVE_S, self._entiteetti_viive)

    @callback
    def _entiteetti_viive(self, _nyt: datetime) -> None:
        self._entiteetti_ajastin = None
        self._tausta(self.ilmoita_entiteetit(), "entiteetit")

    def keraa_entiteetit(self) -> list[dict[str, Any]]:
        """Ohjattavat (climate, light, switch) ensin, sitten anturit (vain lämpö, kosteus,
        läsnäolo/liike); yhteensä enintään 300. Rivi: entiteetti, nimi?, alue?, laite_tunniste?,
        kanava? (Shelly switch/light, Hub v5.60)"""
        entiteetit = er.async_get(self.hass)
        laitteet = dr.async_get(self.hass)
        alueet = ar.async_get(self.hass)
        ohjattavat: list[dict[str, Any]] = []
        anturit: list[dict[str, Any]] = []
        # 0.11.2 (🔴 katselmointi 14.12.2026, yksityisyys): «Jaettavat entiteetit» -valinta ei vaikuttanut mihinkään, joten
        # kaikki ohjattavat ja anturit lähtivät Varttivahtiin. Kun valinta on tehty, ilmoitetaan vain valitut.
        # Tyhjä valinta = aiempi käytös (kaikki ohjattavat ja tunnistetut anturit), jotta nykyiset liitokset eivät katkea.
        valitut = {e for e in ((getattr(self._entry, "options", None) or {}).get(CONF_ENTITEETIT) or []) if isinstance(e, str)}
        for tila in sorted(self.hass.states.async_all(OHJATTAVAT + ANTURIT), key=lambda s: s.entity_id):
            if valitut and tila.entity_id not in valitut:
                continue
            merkinta = entiteetit.async_get(tila.entity_id)
            anturi = tila.domain in ANTURIT
            if anturi and not on_anturi(tila, merkinta):
                continue
            rivi: dict[str, Any] = {"entiteetti": tila.entity_id}
            if isinstance(tila.name, str) and tila.name:
                rivi["nimi"] = tila.name
            laite = laitteet.async_get(merkinta.device_id) if merkinta and merkinta.device_id else None
            alue_id = merkinta.area_id if merkinta else None
            if not alue_id and laite is not None:
                alue_id = laite.area_id
            alue = alueet.async_get_area(alue_id) if alue_id else None
            if alue is not None:
                rivi["alue"] = alue.name
            tunniste = laite_tunniste(laite, merkinta.platform if merkinta else None)
            if tunniste:
                rivi["laite_tunniste"] = tunniste
            # Hub v5.60: monikanavaisen Shellyn lähtö (0–7), vain kun unique_id kertoo sen varmasti.
            kanava = shelly_kanava(tila.domain, merkinta)
            if kanava is not None:
                rivi["kanava"] = kanava
            if anturi:
                # 0.6.0 (Hub v5.61): luokka ja yksikkö, jotta Varttivahti tarjoaa oikeat anturit oikeisiin rooleihin.
                luokka = laiteluokka(tila, merkinta)
                if luokka:
                    rivi["luokka"] = luokka
                yksikko = tila.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
                if isinstance(yksikko, str) and yksikko:
                    rivi["yksikko"] = yksikko[:16]
            (anturit if anturi else ohjattavat).append(rivi)
        anturit.sort(key=lambda r: (LUOKKA_JARJESTYS.get(r.get("luokka"), 9), r["entiteetti"]))
        rivit = ohjattavat + anturit
        if len(rivit) > ENTITEETIT_MAX:
            if not self._liikaa_kirjattu:
                _LOGGER.warning(
                    "Entiteettejä %d (ohjattavia %d, antureita %d); Varttivahtiin ilmoitetaan %d, "
                    "ohjattavat ensin",
                    len(rivit), len(ohjattavat), len(anturit), ENTITEETIT_MAX,
                )
                self._liikaa_kirjattu = True
            rivit = rivit[:ENTITEETIT_MAX]
        return rivit

    async def ilmoita_entiteetit(self) -> None:
        """Lähetä entiteettilista, jos se muuttui (tai edellinen lähetys epäonnistui)."""
        if self.tunnus_kumottu:
            return
        rivit = self.keraa_entiteetit()
        if rivit == self._lahetetyt_entiteetit:
            return
        try:
            vastaus = await laheta(
                self.hass, self._palvelin, self._tunnus, POLKU_ENTITEETIT, {"entiteetit": rivit}
            )
        except TunnusVirhe as err:
            if err.kumottu:
                await self.kumoa_tunnus("entiteetit")
            else:
                _LOGGER.debug("Entiteettilistan lähetys epäonnistui: %s", err)
            return
        except VarttivahtiVirhe as err:
            _LOGGER.debug("Entiteettilistan lähetys epäonnistui: %s", err)
            return
        self._lahetetyt_entiteetit = rivit
        # Aakkosjärjestyksessä (lista lähetetään luokan mukaan järjestettynä, 0.6.0).
        self.ilmoitetut_anturit = sorted(
            r["entiteetti"] for r in rivit if r["entiteetti"].split(".", 1)[0] in ANTURIT
        )
        _LOGGER.info(
            "Entiteettilista lähetetty: %d, Varttivahti hyväksyi %s", len(rivit), vastaus.get("entiteetteja")
        )


def mukana_ohjattavat(at: dict[str, Any]) -> list[str]:
    return [e["entiteetti"] for e in at["entiteetit"] if not e["suojattu"]]


@callback
def _lisatty_tai_poistettu(data: dict[str, Any]) -> bool:
    eid = data.get("entity_id")
    if not isinstance(eid, str) or eid.split(".", 1)[0] not in OHJATTAVAT + ANTURIT:
        return False
    return data.get("old_state") is None or data.get("new_state") is None


def _nimi(vaihe: dict[str, Any]) -> str:
    return "lepotila" if vaihe.get("lepo") else f"vaihe {vaihe['id']}"


def _arvo_teksti(vaihe: dict[str, Any], tavoite: float | None = None) -> str:
    if vaihe["toimi"] != "aseta_c":
        return ""
    arvo = tavoite if tavoite is not None else vaihe["arvo"]
    return f" {arvo:.1f} °C"


def _kuittaus(
    vid: str, ok: bool, luettu: dict[str, Any], aika: datetime, kuiva: bool = False
) -> dict[str, Any]:
    """Kuittaus LUETULLA tilalla; tuntematon arvo on null, ei pyydetty arvo."""
    kuittaus: dict[str, Any] = {
        "id": vid,
        "ok": ok,
        "tila": {"paalla": luettu["paalla"], "tavoite_c": luettu["tavoite_c"]},
        "aika": aika.isoformat(),
    }
    if kuiva:
        kuittaus["kuiva"] = True
    return kuittaus
