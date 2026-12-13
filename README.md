# Varttivahti for Home Assistant

**[Suomeksi](#suomeksi) · [English](#english)**

## Suomeksi

Tuo Varttivahdin tiedot Home Assistantiin antureiksi omia automaatioitasi varten: pörssihinta, seuraava halpa jakso, halpa nyt, varaajan nostosuositus ja älylatauksen tila.

- Vaatii Home Assistantin version 2024.12 tai uudemman.
- Yhteys lähtee Home Assistantista Varttivahtiin (HTTPS). Kotiverkkoon ei avata porttia, eikä maksullista Home Assistant Cloudia (Nabu Casa) tarvita.
- Integraatio ohjaa vain yhtä laitetta: asetuksissa valittua varaajaa (versiosta 0.2, ks. alla). Muuten se on vain luku.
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

### Varaaja seuraa Koti/Poissa-tilaa (0.2)

Midea-varaaja (tai muu `water_heater`-entiteetti) voi seurata Varttivahdin Koti/Poissa-tilaa: Poissa-tilassa varaaja kytketään pois, ennen paluuta se lämmitetään vähintään 60 °C:een (legionella), ja sen jälkeen oma asetuksesi palautetaan.

1. Kytke Varttivahti-sovelluksessa päälle **«Varaaja seuraa Koti/Poissa-tilaa»** (oletus pois).
2. Home Assistant → Varttivahti → *Määritä* → valitse **Varaaja**. Ilman valintaa komentoja ei suoriteta. Tyhjennä kenttä, niin ohjaus loppuu.

- Integraatio hakee komennot minuutin välein (Varttivahti ei yhdistä kotiverkkoosi). Vanhentunutta komentoa ei suoriteta.
- Komennon jälkeen integraatio lukee varaajan tilan Home Assistantista uudelleen ja kuittaa sen. Varttivahti merkitsee komennon vahvistetuksi vain, jos varaajan raportoima tila vastaa pyyntöä (päällä/pois ja tavoite ±0,5 °C). Muuten sovellus näyttää «ei vahvistettu» ja syyn.
- Kun varaaja on valittu, sen tila (päällä/pois, tavoite ja veden lämpö) lähetetään Varttivahtiin kerran minuutissa. Puuttuva lämpö lähetetään tyhjänä, ei nollana.
- Palvelut: `water_heater.turn_on`/`turn_off`, tai jos laite ei tue niitä, `set_operation_mode` (`off` / laitteen oma päällä-tila), sekä `set_temperature`.

## English

Brings Varttivahti data into Home Assistant as sensors for your own automations: spot price, next cheap period, cheap now, water-heater raise recommendation and smart-charging status.

- Requires Home Assistant 2024.12 or newer.
- The connection starts from Home Assistant (HTTPS). No port is opened and Home Assistant Cloud (Nabu Casa) is not needed.
- The integration controls only one device: the water heater you select in its options (from version 0.2, see below). Otherwise it is read-only.
- Missing or stale data shows as *unavailable*, never zero. Forecasts are separate entities (`ennuste: true`).

### Install (HACS)

1. [![Open HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=R7media&repository=varttivahti-homeassistant&category=integration) or HACS → ⋮ → *Custom repositories* → add `https://github.com/R7media/varttivahti-homeassistant`, type *Integration*.
2. Install **Varttivahti** and restart Home Assistant.
3. Create a bridge token in the Varttivahti app (Me → Home Assistant → Create bridge token).
4. Settings → Devices & services → Add integration → *Varttivahti* → enter the token.

Updates arrive automatically through HACS. You can revoke the token in the app at any time.

### Water heater follows Home/Away (0.2)

A Midea water heater (or any `water_heater` entity) can follow Varttivahti's Home/Away (Koti/Poissa) mode: while you are Away it is switched off, before you return it is heated to at least 60 °C (legionella), and then your own setting is restored.

1. In the Varttivahti app, enable **«Varaaja seuraa Koti/Poissa-tilaa»** (water heater follows Home/Away; off by default).
2. Home Assistant → Varttivahti → *Configure* → select the **Water heater**. Without a selection no commands are executed. Clear the field to stop control.

- The integration fetches commands once a minute (Varttivahti never connects to your home network). Expired commands are not executed.
- After a command the integration re-reads the water heater state from Home Assistant and acknowledges it. Varttivahti confirms the command only if the reported state matches the request (on/off and target within ±0.5 °C); otherwise the app shows «not confirmed» with the reason.
- While a water heater is selected, its state (on/off, target and water temperature) is sent to Varttivahti once a minute. A missing temperature is sent as empty, never zero.
- Services: `water_heater.turn_on`/`turn_off`, or `set_operation_mode` (`off` / the device's own on mode) if those are not supported, and `set_temperature`.

## Licence

MIT
