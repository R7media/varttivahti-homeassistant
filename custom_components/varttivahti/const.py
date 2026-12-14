"""Varttivahti-integraation vakiot."""
from datetime import timedelta

DOMAIN = "varttivahti"

CONF_TUNNUS = "tunnus"
CONF_PALVELIN = "palvelin"
CONF_ENTITEETIT = "entiteetit"
CONF_VARAAJA = "varaaja"  # Midea-varaajan water_heater-entiteetti (v0.2)

OLETUS_PALVELIN = "https://owella-hub-api-ps4a.onrender.com"   # Varttivahti-palvelin; ei näy käyttäjälle

# Lukureitti integraatiolle (sopimusluonnos, v3.70). Tunnus kulkee vain otsakkeessa.
POLKU_TILA = "/sahko/v1/ha/tila"
OTSAKE_TUNNUS = "X-Varttivahti-Silta"
RAJAPINTA_VERSIO = 1

# Varaajan Koti/Poissa-ohjaus (rajapinta v5.26): komennot tulevat tila-kyselyssä,
# kuittaus ja lukema lähetetään samalla siltatunnuksella.
POLKU_KUITTAUS = "/sahko/v1/ha/kuittaus"
POLKU_LUKEMA = "/sahko/v1/ha/lukema"

PAIVITYSVALI = timedelta(seconds=60)
KYSELY_AIKARAJA_S = 20

# Pitkä kysely (rajapinta v5.76, integraatio 0.9): kun Hub kertoo tila-vastauksessa
# `odota_tuettu: true`, tila kysytään lisäksi odottaen. Hub vastaa heti, kun aikataulun versio
# muuttuu (esim. Sytytä-käsikomento), joten komento toteutuu sekunneissa minuutin sijaan.
PITKA_KYSELY_MAX_S = 25
PITKA_KYSELY_AIKARAJA_S = 35
# Hub vastasi nopeasti ilman muutosta (ei odottanut): tauko, ettei kysellä silmukassa.
PITKA_KYSELY_MIN_KESTO_S = 5
PITKA_KYSELY_TAUKO_S = 30
# Verkkovirhe tai 5xx: tauko ennen seuraavaa yritystä; 429: pidempi.
PITKA_KYSELY_VIRHETAUKO_S = 30
PITKA_KYSELY_RAJATAUKO_S = 60

# Palvelimen tila vanhenee: yli tämän ikäistä tietoa ei esitetä ajantasaisena.
TIETO_VANHENEE = timedelta(minutes=30)

# Paikallinen ohjaus (rajapinta v5.34): Hub laatii aikataulun, Home Assistant suorittaa
# sen paikallisesti ja jatkaa tallennetulla aikataululla, kun Hub ei vastaa.
POLKU_AIKATAULU = "/sahko/v1/ha/aikataulu"
POLKU_ENTITEETIT = "/sahko/v1/ha/entiteetit"
AIKATAULU_VERSIO = 1
AIKATAULU_HAKUVALI = timedelta(minutes=15)
# Entiteettilista lähetetään viiveellä, jotta monta muutosta peräkkäin = yksi lähetys.
ENTITEETIT_VIIVE_S = 60
ENTITEETIT_MAX = 300
# Kuittausjono (Hub ei vastaa): erä enintään 500, jono ja ikä rajattu.
KUITTAUS_ERA = 500
KUITTAUS_JONO_MAX = 5000
KUITTAUS_IKA_MAX = timedelta(days=7)

# Anturit (rajapinta v5.36/v5.37): entiteettilistaan myös lämpö-, kosteus- ja
# läsnäoloanturit (laite_tunniste), lukemat liitetyistä antureista.
POLKU_LUKEMAT = "/sahko/v1/ha/lukemat"
LUKEMAT_VALI = timedelta(seconds=60)        # muuttuneet noin minuutin välein
LUKEMAT_KAIKKI_VALI = timedelta(minutes=10)  # jokainen liitetty vähintään 10 min välein
LUKEMAT_ERA = 200
LUKEMAT_EI_LIITETTY_TAUKO = timedelta(hours=1)
# 0.9.2: liitetyn anturin muutos lähetetään heti (kooste LUKEMAT_HETI_VIIVE_S, väli vähintään
# LUKEMAT_HETI_VALI_S), jotta esim. kylpyhuoneen kosteus käynnistää puhaltimen suihkun alussa.
LUKEMAT_HETI_VIIVE_S = 3.0
LUKEMAT_HETI_VALI_S = 10.0
# Hubin yhteinen raja 20 kutsua / min / tunnus. Lukemat lähetetään vain, jos
# viimeisen minuutin kutsuja on alle KUTSURAJA_MIN - LUKEMAT_VARA (tila, aikataulu,
# kuittaukset ja varaajan lukema menevät edelle).
KUTSURAJA_MIN = 20
LUKEMAT_VARA = 6

# Vahdit (rajapinta v5.57): esim. pakkasvahti ohjaa laitetta paikallisesti HA-anturin
# lukeman mukaan. Arvio anturin tilamuutoksesta ja varmistuksena tällä välillä.
VAHTI_TARKISTUS = timedelta(seconds=60)

# Tilaraportti (rajapinta v5.73): ohjattavien laitteiden tila (päällä/pois) Hubiin samalla
# siltatunnuksella kuin lukemat; muuttuneet noin minuutin välein, kaikki vähintään 10 min välein.
POLKU_TILAT = "/sahko/v1/ha/tilat"
TILAT_VALI = timedelta(seconds=60)
TILAT_KAIKKI_VALI = timedelta(minutes=10)
# 0.11 (Hub v5.81): Hub luopuu puhaltimen paikallisesta ohjauksesta, jos raportti on yli 15 min
# vanha. Puhallinrivi lähetetään siksi vähintään 5 min välein (marginaali kutsurajalle ja katkoille).
TILAT_PUHALLIN_VALI = timedelta(minutes=5)
TILAT_ERA = 200
