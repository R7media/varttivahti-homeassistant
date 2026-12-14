# Varttivahti for Home Assistant

**[Suomeksi](#suomeksi) · [English](#english)**

## Suomeksi

Tuo Varttivahdin tiedot Home Assistantiin antureiksi omia automaatioitasi varten: pörssihinta, seuraava halpa jakso, halpa nyt, varaajan nostosuositus ja älylatauksen tila.

- Vaatii Home Assistantin version 2024.12 tai uudemman.
- Yhteys lähtee Home Assistantista Varttivahtiin (HTTPS). Kotiverkkoon ei avata porttia, eikä maksullista Home Assistant Cloudia (Nabu Casa) tarvita.
- Ohjaus: asetuksissa valittu varaaja (versiosta 0.2) ja Optimi-paketissa sovelluksessa ohjattaviksi liitetyt laitteet (paikallinen ohjaus, versiosta 0.3, ks. alla). Muuten integraatio on vain luku.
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
| `sensor.…_aikataulu` | Paikallisen ohjauksen aikataulu voimassa asti (diagnostiikka) |

### Varaaja seuraa Koti/Poissa-tilaa (0.2)

Midea-varaaja (tai muu `water_heater`-entiteetti) voi seurata Varttivahdin Koti/Poissa-tilaa: Poissa-tilassa varaaja kytketään pois, ennen paluuta se lämmitetään vähintään 60 °C:een (legionella), ja sen jälkeen oma asetuksesi palautetaan.

1. Kytke Varttivahti-sovelluksessa päälle **«Varaaja seuraa Koti/Poissa-tilaa»** (oletus pois).
2. Home Assistant → Varttivahti → *Määritä* → valitse **Varaaja**. Ilman valintaa komentoja ei suoriteta. Tyhjennä kenttä, niin ohjaus loppuu.

- 0.9: laite, joka palaa «ei saatavilla» -tilasta (esim. Zigbee-verkko takaisin), saa voimassa olevan vaiheen uudelleen; sitä ei tulkita käsinmuutokseksi. Sama vaihe uudella sisällöllä (Sytytä → Sammuta) sovelletaan aina.
- Integraatio hakee komennot minuutin välein (Varttivahti ei yhdistä kotiverkkoosi). Vanhentunutta komentoa ei suoriteta.
- Komennon jälkeen integraatio lukee varaajan tilan Home Assistantista uudelleen ja kuittaa sen. Varttivahti merkitsee komennon vahvistetuksi vain, jos varaajan raportoima tila vastaa pyyntöä (päällä/pois ja tavoite ±0,5 °C). Muuten sovellus näyttää «ei vahvistettu» ja syyn.
- Kun varaaja on valittu, sen tila (päällä/pois, tavoite ja veden lämpö) lähetetään Varttivahtiin kerran minuutissa. Puuttuva lämpö lähetetään tyhjänä, ei nollana.
- Palvelut: `water_heater.turn_on`/`turn_off`, tai jos laite ei tue niitä, `set_operation_mode` (`off` / laitteen oma päällä-tila), sekä `set_temperature`.

### Paikallinen ohjaus (0.3)

Varttivahti laskee lattialämmityksen, valaistuksen ja releiden aikataulun palvelimella hintojen mukaan, ja Home Assistant suorittaa sen paikallisesti omilla palveluillaan (`climate.set_temperature`, `climate.turn_on`/`turn_off`, `light.turn_on`/`turn_off`, `switch.turn_on`/`turn_off`). Laitteet voivat olla mitä tahansa, mitä Home Assistant ohjaa: Shelly, Zigbee, Z-Wave, Matter.

- **Vaatii Optimi-paketin.** Plus ja maksuton näkevät Home Assistantissa vain hinnat ja suositukset.
- **Roolit ja huoneet valitaan Varttivahti-sovelluksessa:** Oma → Home Assistant → *Ohjattavat laitteet*. Integraatio ilmoittaa Varttivahdille käytettävissä olevat `climate`-, `light`- ja `switch`-entiteetit nimineen ja alueineen (enintään 300), kun ne muuttuvat. Mitään ei ohjata ennen kuin liität laitteen sovelluksessa.
- **Toimii Varttivahdin katkon aikana:** aikataulu haetaan heti, kun Varttivahti ilmoittaa uudesta versiosta (tarkistus minuutin välein; versiosta 0.9 alkaen pitkällä kyselyllä sekunneissa, kun Varttivahti tukee sitä), muuten 15 minuutin välein, ja tallennetaan Home Assistantiin, joten ohjaus jatkuu myös uudelleenkäynnistyksen jälkeen ja silloin, kun Varttivahti ei vastaa, aikataulun loppuun (`voimassa_asti`, julkaistut hinnat, noin 12–35 h) asti.
- **Lepotila vaiheiden välissä:** kun vaihe päättyy eikä seuraava ala samalla hetkellä, laite palaa lepotilaan: valaistus pois, lattialämmitys käyttäjän normaaliin lämpöön. Releitä ja suojattuja laitteita ei kosketa. Lepotilaa ei kuitata, se kirjataan lokiin.
- **Sen jälkeen varatila:** jos uutta aikataulua ei saada, termostaatit asetetaan kerran käyttäjän normaaliin lämpöön ja valot ja releet jäävät Home Assistantin omiin ajastuksiin. Hintasäästöä ei arvata. Siirtyminen varatilaan ja siitä pois kirjataan lokiin.
- **Kumottu tunnus lopettaa ohjauksen heti:** kun Varttivahti vastaa, että tunnus on kumottu (401), integraatio siirtyy varatilaan, poistaa tallennetun aikataulun ja pyytää tunnistautumaan uudelleen. Katkos tai palvelinvirhe ei lopeta ohjausta.
- **Suojattuja laitteita ei koskaan ohjata.** Termostaatin tavoite rajataan aina paikallisesti sovelluksessa asetettuihin rajoihin (ja laitteen omiin rajoihin).
- **Käsinmuutos voittaa:** jos muutat laitetta itse (sovellus, kytkin, automaatio), Varttivahti ei palauta sitä ennen aikataulun seuraavaa vaihetta tai lepotilan alkua. Muutos kirjataan lokiin.
- **Kuiva-ajo ja hätäkatkaisin** tulevat aikataulun mukana: kuiva-ajossa integraatio vain kirjaa, mitä tekisi, ja kun komennot on kytketty pois, mitään ei suoriteta.
- **Kuittaus:** jokaisen vaiheen jälkeen integraatio lukee laitteen todellisen tilan (odottaa enintään 15 s) ja kuittaa sen Varttivahtiin. Pyydettyä arvoa ei kopioida; tuntematon tila lähetetään tyhjänä. Katkon aikana kuittaukset odottavat jonossa ja lähtevät, kun yhteys palaa.
- Diagnostiikka-anturi **Aikataulu** (laitteella Varttivahti tai paikkasi nimi): aikataulu voimassa asti, attribuutit `laadittu`, `entiteetteja`, `varatila_kaytossa`, `viimeisin_haku`, `kuittauksia_jonossa`, `aikataulu_versio`, `liitetyt_anturit`, `tunnus_kumottu`.

### Anturit (0.4)

- Integraatio ilmoittaa Varttivahdille ohjattavien laitteiden lisäksi lämpö- ja kosteusanturit (`sensor`, laiteluokka `temperature`/`humidity`) sekä läsnäolo- ja liiketunnistimet (`binary_sensor`, `occupancy`/`motion`/`presence`). Muita antureita ei ilmoiteta. Ohjattavat ensin, yhteensä enintään 300.
- Jokaiselle entiteetille lähetetään mahdollisuuksien mukaan **laitetunniste** (`laite_tunniste`: laitteen MAC-osoite tai Home Assistantin laitetunniste). Sen avulla Varttivahti tunnistaa saman laitteen eri entiteetit ja piilottaa päällekkäiset rivit, esim. Shellyn releen ja sen mittausanturit.
- Kun liität anturin sovelluksessa huoneeseen (rooli *anturi*), sen lukema lähetetään Varttivahtiin: muuttunut arvo noin minuutin välein, muuten vähintään 10 minuutin välein. Arvo lähetetään sellaisenaan (myös *ei saatavilla*); °F-antureita ei muunneta eikä lähetetä. Liittämättömiä antureita ei lähetetä (Varttivahti kertoo ne, ja integraatio pitää niistä tunnin tauon).

### Teho- ja energia-anturit (0.6)

- Integraatio ilmoittaa myös teho- (`power`, W/kW) ja energia-anturit (`energy`, Wh/kWh/MWh). Jokaisella anturilla on mukana laiteluokka ja yksikkö, jotta Varttivahti tarjoaa oikean anturin oikeaan käyttöön: lämpö- ja kosteusanturit huoneisiin, teho- ja energia-anturit laitteen kulutukseksi. Lista järjestetään luokittain: huoneanturit ensin, sitten läsnäolo, teho ja energia.
- Kun valitset sovelluksessa Home Assistant -laitteelle teho- tai energia-anturin, integraatio lähettää sen lukemat Varttivahtiin. Laitteen kulutus näkyy silloin Energia- ja Kulutus-näkymissä Shelly-laitteiden rinnalla. Energia lähetetään kertymälukemana, ja Varttivahti jakaa sen tunneille. Puuttuva lukema on tyhjä, ei nolla.

### Vahdit (0.7)

- Vahti (esim. **pakkasvahti** tai kosteusvahti) ohjaa yhtä laitetta Home Assistantin oman anturin lukeman mukaan. Vahti, sen anturi ja rajat valitaan Varttivahti-sovelluksessa; integraatio saa ne aikataulun mukana ja päättää paikallisesti, joten vahti toimii myös Varttivahdin katkon aikana.
- **Rajat ja hystereesi:** suunta *alle* sytyttää laitteen, kun lukema on enintään päälle-rajan, ja sammuttaa, kun lukema on vähintään pois-rajan (suunta *yli* päinvastoin). Rajojen välissä laite jää ennalleen.
- **Lyhin käynti ja tauko:** tilaa ei vaihdeta ennen kuin laitteen nykyinen tila on kestänyt asetetun ajan (`min_kaynti_min`, `min_tauko_min`).
- **Hiljainen anturi:** jos anturilla ei ole numeerista lukemaa (esim. *ei saatavilla*) tai lukema on vanhempi kuin `hiljaa_min`, laite asetetaan vahdin hiljaa-tilaan: päälle, pois tai ennalleen. °F-lämpö muunnetaan celsiuksiksi.
- **Arvio** anturin muuttuessa ja varmistuksena minuutin välein. Komento lähetetään vain, jos laite ei jo ole halutussa tilassa (`switch`/`light`.`turn_on`/`turn_off`, termostaatti kuten paikallisessa ohjauksessa, muut `homeassistant.turn_on`/`turn_off`).
- **Komennot vain, kun vahti ohjaa:** kuiva-ajossa (tai kun ohjaus ei ole päällä) integraatio kirjaa lokiin vain «tekisi: …» kerran tilannetta kohden, syineen. Aikataulun hätäkatkaisin (komennot pois) estää myös vahtien komennot.
- **Vahti voittaa:** vahdin laitetta ei ohjata aikataulun vaiheilla eikä varatilalla. Vahdit jatkavat tallennetuilla asetuksilla myös aikataulun päätyttyä; kumottu tunnus lopettaa ne.
- Vahtikomentoja ei kuitata Varttivahtiin (niillä ei ole vaihetunnusta); ne kirjataan lokiin. Diagnostiikka-anturin **Aikataulu** attribuutit `vahteja` (käytössä olevat) ja `vahdit_kuiva` (joista kuiva-ajossa).

### Laitteiden tila (0.8)

- Integraatio kertoo Varttivahdille, onko jokainen sen ohjaama laite (aikataulun laitteet: valaistus, puhallin, lattialämmitys, varaaja, rele, vahti ym.; ei antureita) **päällä vai pois**. Näin sovellus näyttää laitteen todellisen tilan, ei pelkkää aikataulua.
- Tila luetaan Home Assistantista: kytkin, valo, puhallin ja `input_boolean` *on*/*off*; termostaatti ja varaaja ovat pois vain tilassa *off*. Jos laite ei ole saatavilla tai tila on tuntematon, tila lähetetään tyhjänä (ei arvata). Aikana lähetetään tilan viimeisin muutoshetki.
- Vahdin laitteella mukana vahdin tunniste sekä viimeisimmän vahtipäätöksen syy (*ehto* = lukema rajalla, *hiljaa* = anturi hiljaa, *kuiva* = kuiva-ajo, vain kirjattu) ja tieto, lähettikö integraatio itse viimeisimmän komennon. Jos laitteen tila on muuttunut vahdin komennon jälkeen muuta kautta, syytä ei arvata.
- Muuttunut tila lähetetään noin minuutin välein, muuten jokainen vähintään 10 minuutin välein, ja kerran heti aikataulun haun jälkeen. Lukemien tavoin tilat väistävät, kun Varttivahdin kutsuraja lähestyy.
- **Kanava (Shelly):** monikanavaisen Shellyn (esim. Plus 2PM, Pro 4PM) kytkin- ja valoriveille lisätään entiteettilistaan lähdön numero (`kanava`, 0–7), jotta Varttivahti tunnistaa saman fyysisen lähdön myös Shelly-yhteyden kautta. Numero luetaan vain Shelly-integraation tunnisteesta; jos se ei ole varma, kanavaa ei lähetetä.
- Diagnostiikka-anturin **Aikataulu** attribuutit `tiloja_raportoitu` (viimeisimmän erän rivit) ja `tilat_viimeksi` (aika).

### Ohjauksen varmistus ja diagnostiikka (0.10)

- **Lokikirja:** jokainen Varttivahdin ohjaustoimi näkyy laitteen Lokikirjassa, esim. «Varttivahti: päälle (käsikomento sovelluksesta)», «pois (ajastus)» tai «päälle – epäonnistui: entiteetti ei ole saatavilla». Myös havaittu käsinmuutos ja laitteen paluu saataville kirjataan.
- **Anturi «Ohjaus»** (diagnostiikka): attribuutti `laitteet` kertoo jokaisesta ohjattavasta laitteesta, mitä Varttivahti haluaa nyt (`haluttu`, `syy`, `vaihe_loppuu`), laitteen todellisen tilan (`tila`), vastaako se pyyntöä (`vastaa`), onko käsinmuutos voimassa ja viimeisimmän ohjaustoimen. `eivat_vastaa` listaa laitteet, joiden tila poikkeaa pyynnöstä.
- **Binäärianturi «Yhteys Varttivahtiin»** (diagnostiikka): päällä, kun Varttivahti on vastannut 3 minuutin sisällä. Attribuutit: viimeisin onnistunut yhteys, viimeisin virhe ja onko välitön komentokanava käytössä.
- **Lataa diagnostiikka:** Asetukset → Laitteet ja palvelut → Varttivahti → ⋮ → Lataa diagnostiikka. Tiedostossa on aikataulu, laitteiden tila ja 100 viimeisintä ohjaustoimea; siltatunnus ja palvelimen osoite on peitetty. Tiedoston voi liittää tukipyyntöön.
- Liitetyn anturin (esim. kylpyhuoneen kosteus) muutos lähetetään Varttivahtiin noin 3 sekunnissa.

### Puhaltimen paikallinen ohjaus (0.11)

- Kosteusohjattu puhallin (esim. kylpyhuone) ohjataan nyt **Home Assistantissa paikallisesti** kosteusanturin lukeman mukaan, ei aikataulun vaiheilla. Varttivahti lähettää aikataulun mukana puhaltimen säännön (rajat, perustaso, lukot ja saunatauot); integraatio päättää heti anturin muuttuessa ja varmistuksena minuutin välein. Jos Varttivahti ei pysty antamaan sääntöä (esim. anturi puuttuu), puhallinta ohjataan vaiheilla kuten ennen.
- **Käynnistys**, kun kosteus on vähintään käynnistysrajan (`paalle_raja`) tai perustasosta laskettu raja (`kaynnistys_perustasosta`), tai kun kosteus nousee nopeasti (vähintään `nousu_rh` prosenttiyksikköä `nousu_ikkuna_min` minuutissa).
- **Pysäytys**, kun kosteus on laskenut pysäytysrajaan (`pois_raja`) ja lyhin käyntiaika (`min_kaynti_min`) on täynnä. Pisimmän käyntiajan (`max_kaynti_min`) jälkeen puhallin pysäytetään ja pidetään tauko (`max_tauko_min`), jonka aikana vain käynnistysraja tai nopea nousu käynnistää sen.
- **Etusija:** sovelluksen lukko voittaa kaiken; saunatauko pitää puhaltimen pois; saunan jälkeinen kuivatus pitää sen päällä, kunnes kosteus laskee tai aika loppuu; «ei sammuteta» estää sammutuksen; lämpöraja estää käynnistyksen kylmällä. Hiljainen anturi (ei lukemaa tai vanha lukema): pois tai ennallaan, ei koskaan päälle.
- Komennot vain, kun ohjaus on päällä eikä kuiva-ajo ole käytössä; muuten lokiin «tekisi: …». Puhallinta ei ohjata vaiheilla, lepotilalla eikä varatilalla, ja sääntö jatkaa tallennettuna myös Varttivahdin katkon aikana.
- **Tilaraportti:** puhaltimen rivillä aina päätöksen syy (esim. `paalle_raja`, `akuutti_nousu`, `sauna_tauko`) ja tieto, lähettikö integraatio itse viimeisimmän komennon. Rivi lähetetään heti komennon jälkeen ja vähintään 5 minuutin välein; jos raportti vanhenee (yli 15 min), Varttivahti palaa omaan ohjaukseensa.
- Ohjaustoimet näkyvät Lokikirjassa (esim. «päälle (kosteus nousi nopeasti)») ja anturissa **Ohjaus** (`ohjaa: puhallin`, `haluttu`, `syy`, `lukema`). Diagnostiikka-anturin **Aikataulu** attribuutti `puhaltimia`.

## English

Brings Varttivahti data into Home Assistant as sensors for your own automations: spot price, next cheap period, cheap now, water-heater raise recommendation and smart-charging status.

- Requires Home Assistant 2024.12 or newer.
- The connection starts from Home Assistant (HTTPS). No port is opened and Home Assistant Cloud (Nabu Casa) is not needed.
- Control: the water heater you select in its options (from version 0.2) and, with the Optimi plan, the devices you assign for control in the app (local control, from version 0.3, see below). Otherwise the integration is read-only.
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

### Local control (0.3)

Varttivahti computes a price-based schedule for floor heating, lighting and relays on its server, and Home Assistant executes it locally with its own services (`climate.set_temperature`, `climate.turn_on`/`turn_off`, `light.turn_on`/`turn_off`, `switch.turn_on`/`turn_off`). Devices can be anything Home Assistant controls: Shelly, Zigbee, Z-Wave, Matter.

- **Requires the Optimi plan.** Plus and free plans only see prices and recommendations in Home Assistant.
- **Roles and rooms are assigned in the Varttivahti app:** Oma → Home Assistant → *Ohjattavat laitteet* (controlled devices). The integration reports the available `climate`, `light` and `switch` entities with names and areas (max 300) whenever they change. Nothing is controlled until you assign a device in the app.
- **Works during Varttivahti outages:** the schedule is fetched as soon as Varttivahti reports a new version (checked every minute; from 0.9 within seconds via long polling when Varttivahti supports it), otherwise every 15 minutes, and stored in Home Assistant, so control continues after a restart and while Varttivahti is unreachable, until the end of the schedule (`voimassa_asti`, published prices, roughly 12–35 h).
- **Rest state (lepotila) between steps:** when a step ends and the next one does not start at the same moment, the device returns to its rest state: lights off, floor heating to the user's normal temperature. Relays and protected devices are not touched. Rest states are logged, not acknowledged.
- **Then fallback mode (varatila):** if no new schedule arrives, thermostats are set once to the user's normal temperature and lights and relays are left to Home Assistant's own schedules. No price savings are guessed. Entering and leaving fallback mode is logged.
- **A revoked token stops control immediately:** when Varttivahti answers that the token is revoked (401), the integration switches to fallback mode, deletes the stored schedule and asks you to re-authenticate. Outages and server errors do not stop control.
- **Protected devices are never controlled.** Thermostat targets are always clamped locally to the limits set in the app (and the device's own limits).
- **A manual change wins:** if you change a device yourself (app, switch, automation), Varttivahti does not override it until the next step of the schedule or the start of the rest state. The change is logged.
- **Dry run and kill switch** come with the schedule: in dry run the integration only logs what it would do, and when commands are disabled nothing is executed.
- **Acknowledgement:** after each step the integration re-reads the device's actual state (waiting up to 15 s) and acknowledges it to Varttivahti. Requested values are never copied; an unknown state is sent empty. During an outage acknowledgements are queued and sent when the connection returns.
- Diagnostic sensor **Schedule** (on the Varttivahti device or your location name): schedule valid until; attributes `laadittu`, `entiteetteja`, `varatila_kaytossa`, `viimeisin_haku`, `kuittauksia_jonossa`, `aikataulu_versio`, `liitetyt_anturit`, `tunnus_kumottu`.

### Sensors (0.4)

- Besides controllable devices, the integration reports temperature and humidity sensors (`sensor`, device class `temperature`/`humidity`) and occupancy/motion/presence sensors (`binary_sensor`) to Varttivahti. Other sensors are not reported. Controllable devices first, at most 300 in total.
- Where available, each entity carries a **device identifier** (`laite_tunniste`: the device's MAC address or Home Assistant device identifier). It lets Varttivahti recognise entities of the same device and hide duplicate rows, e.g. a Shelly relay and its measurement sensors.
- Once you link a sensor to a room in the app (role *anturi*), its reading is sent to Varttivahti: changed values about once a minute, otherwise at least every 10 minutes. Values are sent as-is (including *unavailable*); °F sensors are neither converted nor sent. Unlinked sensors are not sent (Varttivahti reports them and the integration pauses them for an hour).

### Power and energy sensors (0.6)

- The integration also reports power (`power`, W/kW) and energy sensors (`energy`, Wh/kWh/MWh). Each sensor carries its device class and unit so Varttivahti offers the right sensor for the right use: temperature and humidity for rooms, power and energy for a device's consumption. The list is ordered by class: room sensors first, then presence, power and energy.
- When you pick a power or energy sensor for a Home Assistant device in the app, the integration sends its readings to Varttivahti, and the device's consumption appears in the Energy and Consumption views alongside Shelly devices. Energy is sent as a cumulative reading and Varttivahti splits it into hours. A missing reading is empty, not zero.

### Watches (0.7)

- A watch (e.g. a **frost watch** or humidity watch) controls one device according to a Home Assistant sensor reading. The watch, its sensor and limits are chosen in the Varttivahti app; the integration receives them with the schedule and decides locally, so watches keep working during Varttivahti outages.
- **Limits and hysteresis:** direction *alle* (below) switches the device on when the reading is at or below the on-limit and off when it is at or above the off-limit (direction *yli*, above, the other way round). Between the limits the device is left as it is.
- **Minimum run and pause:** the state is not changed until the device's current state has lasted the set time (`min_kaynti_min`, `min_tauko_min`).
- **Silent sensor:** if the sensor has no numeric reading (e.g. *unavailable*) or the reading is older than `hiljaa_min`, the device is put into the watch's silent state: on, off or unchanged. °F temperatures are converted to Celsius.
- **Evaluated** whenever the sensor changes and, as a safeguard, every minute. A command is sent only if the device is not already in the wanted state (`switch`/`light` `turn_on`/`turn_off`, thermostats as in local control, others `homeassistant.turn_on`/`turn_off`).
- **Commands only when the watch controls:** in dry run (or while control is off) the integration only logs «tekisi: …» (would do) once per situation, with the reasons. The schedule's kill switch (commands off) also blocks watch commands.
- **The watch wins:** a watch's device is not controlled by schedule steps or fallback mode. Watches continue with their stored settings after the schedule ends; a revoked token stops them.
- Watch commands are not acknowledged to Varttivahti (they have no step id); they are logged. Diagnostic sensor **Schedule** attributes `vahteja` (active watches) and `vahdit_kuiva` (of which in dry run).

### Device state (0.8)

- The integration tells Varttivahti whether each device it controls (the schedule's devices: lighting, fan, floor heating, water heater, relay, watch etc.; not sensors) is **on or off**, so the app shows the device's real state, not just the schedule.
- The state is read from Home Assistant: switch, light, fan and `input_boolean` *on*/*off*; thermostats and water heaters are off only in state *off*. If the device is unavailable or its state is unknown, the state is sent empty (no guessing). The time sent is the state's last change.
- For a watch's device, the watch id is included, together with the reason for the latest watch decision (*ehto* = reading at a limit, *hiljaa* = sensor silent, *kuiva* = dry run, only logged) and whether the integration itself sent the latest command. If the device state has changed by other means after the watch's command, no reason is guessed.
- Changed states are sent about once a minute, otherwise every device at least every 10 minutes, and once right after the schedule is fetched. Like sensor readings, states give way when Varttivahti's rate limit is near.
- **Channel (Shelly):** for switch and light rows of multi-channel Shelly devices (e.g. Plus 2PM, Pro 4PM) the entity list carries the output number (`kanava`, 0–7) so Varttivahti recognises the same physical output also through its Shelly connection. The number is read only from the Shelly integration's unique id; if it is not certain, no channel is sent.
- Diagnostic sensor **Schedule** attributes `tiloja_raportoitu` (rows in the latest batch) and `tilat_viimeksi` (time).

## Licence

MIT

### Control verification and diagnostics (0.10)

- **Logbook:** every control action by Varttivahti appears in the device's logbook (in Finnish), e.g. «päälle (käsikomento sovelluksesta)», including detected manual changes and failures.
- **Sensor “Control”** (diagnostic): attribute `laitteet` shows for each controlled device what Varttivahti wants now, why, the device's actual state, whether it matches (`vastaa`) and the latest action. `eivat_vastaa` lists mismatches.
- **Binary sensor “Connection to Varttivahti”** (diagnostic): on when Varttivahti has answered within 3 minutes; attributes show the last success, last error and whether the instant command channel is active.
- **Download diagnostics:** Settings → Devices & services → Varttivahti → ⋮ → Download diagnostics (token and server address redacted).
- Linked sensor changes (e.g. bathroom humidity) are sent within about 3 seconds.

### Local fan control (0.11)

- A humidity-controlled fan (e.g. bathroom) is now controlled **locally in Home Assistant** from the humidity sensor reading instead of schedule steps. Varttivahti sends the fan's rule with the schedule (limits, baseline, locks and sauna pauses); the integration decides immediately when the sensor changes and, as a safeguard, every minute. If Varttivahti cannot give a rule (e.g. no sensor), the fan is controlled by schedule steps as before.
- **Start** when humidity is at least the on-limit (`paalle_raja`) or the baseline-derived limit (`kaynnistys_perustasosta`), or when humidity rises quickly (at least `nousu_rh` points within `nousu_ikkuna_min` minutes).
- **Stop** when humidity has fallen to the off-limit (`pois_raja`) and the minimum run (`min_kaynti_min`) has passed. After the maximum run (`max_kaynti_min`) the fan is stopped for a pause (`max_tauko_min`) during which only the on-limit or a quick rise starts it.
- **Priority:** a lock from the app wins; a sauna pause keeps the fan off; drying after the sauna keeps it on until humidity falls or time runs out; «do not switch off» prevents switching off; a temperature limit blocks starting in the cold. Silent sensor (no or stale reading): off or unchanged, never on.
- Commands only when control is on and dry run is off; otherwise the log shows «tekisi: …» (would do). The fan is not controlled by steps, rest state or fallback mode, and the stored rule continues during Varttivahti outages.
- **State report:** the fan's row always carries the decision reason (e.g. `paalle_raja`, `akuutti_nousu`, `sauna_tauko`) and whether the integration itself sent the latest command. It is sent right after a command and at least every 5 minutes; if the report goes stale (over 15 min), Varttivahti falls back to its own control.
- Actions appear in the logbook and in the **Control** sensor (`ohjaa: puhallin`, `haluttu`, `syy`, `lukema`). Diagnostic sensor **Schedule** attribute `puhaltimia`.

