"""Ohjauksen todennettavuus (0.10, Niko 14.12.2026: «pitäisi saada näkymä Home Assistant päähän,
josta voin varmistaa ja sinä voisit varmistaa, että ohjaus toimii oikein»).

- Jokainen ohjaustoimi (vaihe, lepotila, vahti, varatila, käsinmuutos, laitteen paluu) kirjataan
  muistiin (100 viimeisintä) ja Home Assistantin tapahtumaksi `varttivahti_ohjaus`, joka näkyy
  Lokikirjassa laitteen kohdalla («Varttivahti: päälle (käsikomento)»).
- Diagnostiikka-anturi «Ohjaus» näyttää jokaisen ohjattavan laitteen: mitä Varttivahti haluaa nyt,
  miksi, mikä laitteen todellinen tila on ja vastaako se pyyntöä.
- Siltatunnusta ei kirjata mihinkään.
"""
from __future__ import annotations

from collections import deque
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

TAPAHTUMA = "varttivahti_ohjaus"
HISTORIA_MAX = 100

TOIMI_TEKSTI = {
    "paalle": "päälle",
    "pois": "pois",
    "aseta_c": "lämpötila",
    "kasinmuutos": "käsinmuutos havaittu, ohjaus odottaa seuraavaa vaihetta",
    "palasi": "laite palasi saataville, ohjaus palautetaan",
}
SYY_TEKSTI = {
    "kasikomento": "käsikomento sovelluksesta",
    "halpa": "halpa hinta",
    "kallis": "kallis hinta",
    "ajastus": "ajastus",
    "aikataulu": "ajastus",
    "lepotila": "lepotila",
    "varatila": "varatila (Varttivahti ei vastaa)",
    "kuiva_ajo": "kuiva-ajo, ei suoritettu",
    "vahti": "vahti",
    "puhallin": "puhallin",
    # 0.11: puhaltimen paikallinen kosteusohjaus (Hub v5.81)
    "paalle_raja": "kosteus ylitti käynnistysrajan",
    "perustaso": "kosteus nousi perustasosta",
    "akuutti_nousu": "kosteus nousi nopeasti",
    "jatko": "kosteus yhä koholla",
    "min_kaynti": "vähimmäiskäyntiaika kesken",
    "max_kaynti_tauko": "enimmäiskäyntiaika täynnä, tauko",
    "pois_raja": "kosteus laski pysäytysrajaan",
    "lampo_esto": "liian kylmä",
    "lukko": "lukittu sovelluksesta",
    "sauna_tauko": "saunatauko",
    "kuivatus": "kuivatus saunan jälkeen",
    "ei_sammuteta": "ei sammuteta",
    "hiljaa": "anturi hiljaa",
}


class Ohjausloki:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.historia: deque[dict[str, Any]] = deque(maxlen=HISTORIA_MAX)
        self.viimeisin: dict[str, dict[str, Any]] = {}

    def kirjaa(
        self,
        entiteetti: str,
        toimi: str,
        lahde: str,
        syy: str | None = None,
        ok: bool | None = True,
        virhe: str | None = None,
        arvo: float | None = None,
        vaihe: str | None = None,
    ) -> None:
        rivi = {
            "aika": dt_util.utcnow().isoformat(),
            "entiteetti": entiteetti,
            "toimi": toimi,
            "lahde": lahde,
            "syy": syy,
            "ok": ok,
            "virhe": virhe,
            "arvo": arvo,
            "vaihe": vaihe,
        }
        self.historia.append(rivi)
        self.viimeisin[entiteetti] = rivi
        self.hass.bus.async_fire(TAPAHTUMA, {"entity_id": entiteetti, **{k: v for k, v in rivi.items() if k != "entiteetti"}})


def kuvaus(data: dict[str, Any]) -> str:
    """Lokikirjan teksti suomeksi: «päälle (käsikomento sovelluksesta)», virheessä «epäonnistui: …»."""
    toimi = TOIMI_TEKSTI.get(data.get("toimi") or "", data.get("toimi") or "")
    if data.get("toimi") == "aseta_c" and isinstance(data.get("arvo"), (int, float)):
        toimi = f"lämpötila {data['arvo']:.1f} °C"
    syy = data.get("syy") or data.get("lahde")
    teksti = f"{toimi} ({SYY_TEKSTI.get(syy, syy)})" if syy else toimi
    if data.get("ok") is False:
        teksti += f" – epäonnistui: {data.get('virhe') or 'tuntematon syy'}"
    elif data.get("ok") is None:
        teksti += " – ei suoritettu"
    return teksti
