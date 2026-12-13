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

# Palvelimen tila vanhenee: yli tämän ikäistä tietoa ei esitetä ajantasaisena.
TIETO_VANHENEE = timedelta(minutes=30)
