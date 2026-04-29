"""Link invoice, shipment, and contract keys from DUX output."""

from __future__ import annotations

from app.schemas.dux import DuxBundle


class EntityLink:
    def __init__(self, bundle: DuxBundle) -> None:
        self._bundle = bundle
        inv = bundle.invoice
        self.invoice_number = inv.invoice_number
        self.shipment_key = (inv.shipment_id or "").strip() or None
        sh = bundle.shipment
        if sh and not self.shipment_key:
            self.shipment_key = (sh.shipment_id or "").strip() or None
        self.carrier_name = (inv.carrier_name or "").strip() or None
        self.contract_carrier = (
            (bundle.contract.carrier_name or "").strip() if bundle.contract else None
        )
        self.lane = (bundle.contract.lane or "").strip() if bundle.contract else None

    def summary(self) -> dict[str, str | None]:
        return {
            "invoice_number": self.invoice_number,
            "shipment_key": self.shipment_key,
            "carrier_name": self.carrier_name,
        }

    def carrier_match(self) -> bool:
        if not self.carrier_name or not self.contract_carrier:
            return True
        return self.carrier_name.casefold() == self.contract_carrier.casefold()

    def shipment_ids_aligned(self) -> bool:
        inv, sh = self._bundle.invoice, self._bundle.shipment
        if not sh or not (inv.shipment_id and sh.shipment_id):
            return True
        return inv.shipment_id == sh.shipment_id
