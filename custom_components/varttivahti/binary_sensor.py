"""Binäärisensorit. Tuntematon tai vanha tieto = unavailable."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import VarttivahtiCoordinator
from .sensor import _Pohja


class TotuusSensori(_Pohja, BinarySensorEntity):
    def __init__(self, coordinator, entry_id, avain) -> None:
        super().__init__(coordinator, entry_id, avain)
        self._avain = avain

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.totuus(self._avain)

    @property
    def extra_state_attributes(self) -> dict:
        # Vaihe 1: suositus on vain tieto. Mitään laitetta ei ohjata.
        if self._avain != "nosta_varaajaa":
            return {}
        attr: dict = {"kuiva_ajo": True}
        syy = self.coordinator.nosta_syy()
        if syy:
            attr["syy"] = syy
        return attr


class YhteysSensori(CoordinatorEntity[VarttivahtiCoordinator], BinarySensorEntity):
    """0.10 (diagnostiikka): yhteys Varttivahtiin. Päällä = onnistunut vastaus 3 min sisällä.
    Attribuutit: viimeisin onnistunut, viimeisin virhe, onko välitön komentokanava (pitkä kysely) käytössä."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "yhteys"

    def __init__(self, coordinator, entry_id) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_yhteys"
        from .sensor import laite
        self._attr_device_info = laite(coordinator, entry_id)

    @property
    def available(self) -> bool:
        return True  # yhteyden puute näytetään «pois»-tilana, ei «ei saatavilla»

    @property
    def is_on(self) -> bool:
        return self.coordinator.yhteys_tila()["ok"]

    @property
    def extra_state_attributes(self) -> dict:
        return {k: v for k, v in self.coordinator.yhteys_tila().items() if k != "ok"}


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    c: VarttivahtiCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            TotuusSensori(c, entry.entry_id, "halpa_nyt"),
            TotuusSensori(c, entry.entry_id, "nosta_varaajaa"),
            YhteysSensori(c, entry.entry_id),
        ]
    )
