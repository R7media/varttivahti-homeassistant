"""Binäärisensorit. Tuntematon tai vanha tieto = unavailable."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity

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


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    c: VarttivahtiCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [TotuusSensori(c, entry.entry_id, "halpa_nyt"), TotuusSensori(c, entry.entry_id, "nosta_varaajaa")]
    )
