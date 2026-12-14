"""Sensorit. Puuttuva tai vanha tieto = unavailable, ei nollaa."""
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import VarttivahtiCoordinator

KIRJOITUS_AIKA = "c/kWh"


def laite(coordinator: VarttivahtiCoordinator, entry_id: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name=coordinator.paikka.get("nimi") or "Varttivahti",
        manufacturer="Varttivahti",
        entry_type="service",
    )


class _Pohja(CoordinatorEntity[VarttivahtiCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry_id: str, avain: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_{avain}"
        self._attr_translation_key = avain
        self._attr_device_info = laite(coordinator, entry_id)


class HintaSensori(_Pohja, SensorEntity):
    """Pörssihinta nyt, c/kWh sis. ALV. Ennusteelle oma entiteetti (`ennuste: true`)."""

    _attr_native_unit_of_measurement = KIRJOITUS_AIKA
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator, entry_id, avain, lahde: str, ennuste: bool) -> None:
        super().__init__(coordinator, entry_id, avain)
        self._lahde = lahde
        self._ennuste = ennuste

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        return self.coordinator.hinta_snt(self._lahde)

    @property
    def extra_state_attributes(self) -> dict:
        jakso = self.coordinator.jakso(self._lahde) or {}
        attr = {"ennuste": self._ennuste, "sisaltaa": "ALV, ei marginaalia"}
        if jakso.get("alku"):
            attr["alku"] = jakso["alku"]
            attr["kesto_min"] = jakso.get("kesto")
        return attr


class SeuraavaHalpaSensori(_Pohja, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self):
        jakso = self.coordinator.seuraava_halpa()
        return dt_util.parse_datetime(jakso["alku"]) if jakso else None

    @property
    def extra_state_attributes(self) -> dict:
        jakso = self.coordinator.seuraava_halpa() or {}
        return {
            "loppu": jakso.get("loppu"),
            "keskihinta_snt": jakso.get("keskihinta_snt"),
            "ennuste": bool(jakso.get("ennuste", False)),
        }


class AlylatausSensori(_Pohja, SensorEntity):
    """Älylatauksen päätös ja syy. Vaihe 1: vain tieto, kuiva-ajo."""

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> str | None:
        tila = (self.coordinator.alylataus() or {}).get("tila")
        return tila if isinstance(tila, str) else None

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.alylataus() or {}
        return {"syy": data.get("syy"), "kuiva_ajo": True}


class AikatauluSensori(SensorEntity):
    """Paikallisen ohjauksen tila (diagnostiikka). Ei koordinaattorin varassa: näkyy myös
    Hubin katkon aikana. Tila = aikataulun voimassaolon loppu; vanha aikataulu näkyy
    menneenä aikana ja `varatila_kaytossa`-attribuuttina, ei ajantasaisena."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "aikataulu"

    def __init__(self, coordinator: VarttivahtiCoordinator, entry_id: str) -> None:
        self._ohjaus = coordinator.aikataulu
        self._attr_unique_id = f"{entry_id}_aikataulu"
        self._attr_device_info = laite(coordinator, entry_id)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._ohjaus.kuuntele(self.async_write_ha_state))

    @property
    def native_value(self):
        return self._ohjaus.voimassa_asti

    @property
    def extra_state_attributes(self) -> dict:
        return self._ohjaus.attribuutit()


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    c: VarttivahtiCoordinator = hass.data[DOMAIN][entry.entry_id]
    id_ = entry.entry_id
    async_add_entities(
        [
            HintaSensori(c, id_, "porssihinta", "hinta", False),
            HintaSensori(c, id_, "ennuste_porssihinta", "ennuste_hinta", True),
            SeuraavaHalpaSensori(c, id_, "seuraava_halpa_jakso"),
            AlylatausSensori(c, id_, "alylataus_tila"),
            AikatauluSensori(c, id_),
            OhjausSensori(c, id_),
        ]
    )


class OhjausSensori(SensorEntity):
    """0.10 (diagnostiikka): ohjattavat laitteet. Tila = laitteiden määrä; attribuutti `laitteet`
    kertoo jokaisesta, mitä Varttivahti haluaa nyt ja miksi, todellisen tilan ja vastaako se pyyntöä,
    `viimeiset` kymmenen viimeisintä ohjaustoimea. Sama tieto Lokikirjassa (tapahtuma varttivahti_ohjaus)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "ohjaus"
    _attr_icon = "mdi:clipboard-check-outline"

    def __init__(self, coordinator: VarttivahtiCoordinator, entry_id: str) -> None:
        self._ohjaus = coordinator.aikataulu
        self._attr_unique_id = f"{entry_id}_ohjaus"
        self._attr_device_info = laite(coordinator, entry_id)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._ohjaus.kuuntele(self.async_write_ha_state))
        self.async_on_remove(self.hass.bus.async_listen("varttivahti_ohjaus", self._toimi))

    @callback
    def _toimi(self, _event) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> int:
        return len(self._ohjaus.laitteet())

    @property
    def extra_state_attributes(self) -> dict:
        laitteet = self._ohjaus.laitteet()
        return {
            "laitteet": laitteet,
            "eivat_vastaa": [e for e, r in laitteet.items() if r.get("vastaa") is False and not r.get("kasinmuutos")],
            "viimeiset": list(self._ohjaus.loki.historia)[-10:],
        }
