"""Varttivahti-integraation vakiot."""
from datetime import timedelta

DOMAIN = "varttivahti"

CONF_TUNNUS = "tunnus"
CONF_PALVELIN = "palvelin"
CONF_ENTITEETIT = "entiteetit"

OLETUS_PALVELIN = "https://owella-hub-api-ps4a.onrender.com"   # Varttivahti-palvelin; ei näy käyttäjälle

# Lukureitti integraatiolle (sopimusluonnos, v3.70). Tunnus kulkee vain otsakkeessa.
POLKU_TILA = "/sahko/v1/ha/tila"
OTSAKE_TUNNUS = "X-Varttivahti-Silta"
RAJAPINTA_VERSIO = 1

PAIVITYSVALI = timedelta(seconds=60)
KYSELY_AIKARAJA_S = 20

# Palvelimen tila vanhenee: yli tämän ikäistä tietoa ei esitetä ajantasaisena.
TIETO_VANHENEE = timedelta(minutes=30)
