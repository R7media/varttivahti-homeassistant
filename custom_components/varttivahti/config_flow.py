"""Asetusten käyttöliittymä: siltatunnus sovelluksesta."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_ENTITEETIT,
    CONF_PALVELIN,
    CONF_TUNNUS,
    CONF_VARAAJA,
    DOMAIN,
    OLETUS_PALVELIN,
)
from .coordinator import TunnusVirhe, VarttivahtiVirhe, hae_tila


def _skeema(edistynyt: bool, palvelin: str = OLETUS_PALVELIN) -> vol.Schema:
    """Palvelinosoite näkyy vain edistyneissä asetuksissa (käyttäjän profiili → edistynyt tila)."""
    kentat: dict = {
        vol.Required(CONF_TUNNUS): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        )
    }
    if edistynyt:
        kentat[vol.Optional(CONF_PALVELIN, default=palvelin)] = str
    return vol.Schema(kentat)


class VarttivahtiConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _tarkista(self, tunnus: str, palvelin: str):
        """Palauttaa (data, virhe)."""
        if not palvelin.startswith("https://"):
            return None, "palvelin_https"
        try:
            return await hae_tila(self.hass, palvelin, tunnus.strip()), None
        except TunnusVirhe:
            return None, "tunnus_virheellinen"
        except VarttivahtiVirhe:
            return None, "yhteys"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        virheet: dict[str, str] = {}
        if user_input is not None:
            tunnus = user_input[CONF_TUNNUS].strip()
            palvelin = user_input.get(CONF_PALVELIN, OLETUS_PALVELIN).strip().rstrip("/")
            data, virhe = await self._tarkista(tunnus, palvelin)
            if virhe:
                virheet["base"] = virhe
            else:
                paikka = data.get("paikka") or {}
                paikka_id = str(paikka.get("id") or palvelin)
                await self.async_set_unique_id(paikka_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=str(paikka.get("nimi") or "Varttivahti"),
                    data={CONF_TUNNUS: tunnus, CONF_PALVELIN: palvelin},
                )
        return self.async_show_form(step_id="user", data_schema=_skeema(self.show_advanced_options), errors=virheet)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        virheet: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            tunnus = user_input[CONF_TUNNUS].strip()
            _, virhe = await self._tarkista(tunnus, entry.data[CONF_PALVELIN])
            if virhe:
                virheet["base"] = virhe
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TUNNUS: tunnus}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TUNNUS): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=virheet,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return VarttivahtiOptionsFlow()


class VarttivahtiOptionsFlow(OptionsFlow):
    """Asetukset: varaajan entiteetti ja jaettavat entiteetit.

    Varaaja (water_heater): Varttivahti ohjaa sitä Koti/Poissa-tilan mukaan vain, kun
    käyttäjä on kytkenyt sovelluksessa «Varaaja seuraa Koti/Poissa-tilaa». Ilman valintaa
    komentoja ei suoriteta. Tyhjennetty valinta poistaa varaajan.

    Jaettavat entiteetit (0.11.2): kun valinta on tehty, Varttivahtiin ilmoitetaan vain valitut entiteetit.
    Tyhjä valinta = kaikki ohjattavat ja tunnistetut anturit (aiempi käytös).
    """

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        nykyiset = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    # suggested_value (ei default): valinnan voi myös tyhjentää.
                    vol.Optional(
                        CONF_VARAAJA,
                        description={"suggested_value": nykyiset.get(CONF_VARAAJA)},
                    ): selector.EntitySelector(selector.EntitySelectorConfig(domain="water_heater")),
                    vol.Optional(
                        CONF_ENTITEETIT,
                        default=nykyiset.get(CONF_ENTITEETIT, []),
                    ): selector.EntitySelector(selector.EntitySelectorConfig(multiple=True)),
                }
            ),
        )
