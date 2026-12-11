# Varttivahti for Home Assistant

**[Suomeksi](#suomeksi) · [English](#english)**

## Suomeksi

Tuo Varttivahdin tiedot Home Assistantiin antureiksi omia automaatioitasi varten: pörssihinta, seuraava halpa jakso, halpa nyt, varaajan nostosuositus ja älylatauksen tila.

- Vaatii Home Assistantin version 2024.12 tai uudemman.
- Yhteys lähtee Home Assistantista Varttivahtiin (HTTPS). Kotiverkkoon ei avata porttia, eikä maksullista Home Assistant Cloudia (Nabu Casa) tarvita.
- **Versio 0.1 on vain luku.** Integraatio ei ohjaa mitään laitetta.
- Puuttuva tai vanhentunut tieto näkyy tilana *ei saatavilla*, ei nollana. Ennusteet ovat omia entiteettejään (`ennuste: true`).

### Asennus (HACS)

1. [![Avaa HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=R7media&repository=varttivahti-homeassistant&category=integration) tai HACS → ⋮ → *Custom repositories* → lisää `https://github.com/R7media/varttivahti-homeassistant`, tyyppi *Integration*.
2. Asenna **Varttivahti** ja käynnistä Home Assistant uudelleen.
3. Luo Varttivahti-sovelluksessa siltatunnus (Oma → Home Assistant → Luo siltatunnus).
4. Home Assistant → Asetukset → Laitteet ja palvelut → Lisää integraatio → *Varttivahti* → syötä tunnus.

Päivitykset tulevat HACSin kautta automaattisesti. Tunnuksen voi kumota sovelluksessa milloin tahansa.

| Entiteetti | Sisältö |
|---|---|
| `sensor.…_porssihinta` | Hinta nyt, c/kWh sis. ALV |
| `sensor.…_ennuste_porssihinta` | Ennustettu hinta (attribuutti `ennuste: true`) |
| `sensor.…_seuraava_halpa_jakso` | Seuraavan halvan jakson alku |
| `binary_sensor.…_halpa_nyt` | Päällä halvan jakson aikana |
| `binary_sensor.…_nosta_varaajaa` | Suositus (vain tieto) |
| `sensor.…_alylataus_tila` | Älylatauksen päätös ja syy |

## English

Brings Varttivahti data into Home Assistant as sensors for your own automations: spot price, next cheap period, cheap now, water-heater raise recommendation and smart-charging status.

- Requires Home Assistant 2024.12 or newer.
- The connection starts from Home Assistant (HTTPS). No port is opened and Home Assistant Cloud (Nabu Casa) is not needed.
- **Version 0.1 is read-only.** The integration controls nothing.
- Missing or stale data shows as *unavailable*, never zero. Forecasts are separate entities (`ennuste: true`).

### Install (HACS)

1. [![Open HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=R7media&repository=varttivahti-homeassistant&category=integration) or HACS → ⋮ → *Custom repositories* → add `https://github.com/R7media/varttivahti-homeassistant`, type *Integration*.
2. Install **Varttivahti** and restart Home Assistant.
3. Create a bridge token in the Varttivahti app (Me → Home Assistant → Create bridge token).
4. Settings → Devices & services → Add integration → *Varttivahti* → enter the token.

Updates arrive automatically through HACS. You can revoke the token in the app at any time.

## Licence

MIT
