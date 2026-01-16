import re
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import MultiWOZDB, Attraction
from tau2.domains.multiwoz.utils import contact_key


class AttractionTools(ToolKitBase):
    """Attraction tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _get_attraction_state(self) -> Dict[str, Any]:
        if self.db.attraction_state is None:
            self.db.attraction_state = {}
        if "bookings" not in self.db.attraction_state:
            self.db.attraction_state["bookings"] = []
        return self.db.attraction_state

    def _require_contact(self, contact_name: str, contact_phone: str) -> None:
        if not contact_name or not contact_phone:
            raise ValueError("contact_name and contact_phone are required")

    def _ensure_booking_contact(
        self, booking: Dict[str, Any], contact_name: str, contact_phone: str
    ) -> None:
        booking_key = contact_key(
            booking.get("contact_name", ""), booking.get("contact_phone", "")
        )
        provided_key = contact_key(contact_name, contact_phone)
        if booking_key != provided_key:
            raise ValueError("Contact does not match booking")

    def _resolve_attraction_id(self, attr_id_or_name: str) -> str:
        for attr in self.db.attractions:
            if str(attr.id).lower() == str(attr_id_or_name).lower():
                return str(attr.id)
        matches = [
            attr
            for attr in self.db.attractions
            if (attr.name or "").lower() == str(attr_id_or_name).lower()
        ]
        if len(matches) == 1:
            return str(matches[0].id)
        if len(matches) > 1:
            raise ValueError(f"Attraction name '{attr_id_or_name}' is not unique")
        raise ValueError(f"Attraction {attr_id_or_name} not found")

    def _get_attraction(self, attr_id: str) -> Attraction:
        resolved_id = self._resolve_attraction_id(attr_id)
        for attr in self.db.attractions:
            if str(attr.id) == resolved_id:
                return attr
        raise ValueError(f"Attraction {attr_id} not found")

    def _ensure_date_format(self, date: str) -> None:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            raise ValueError("date must be YYYY-MM-DD")

    def _has_paid_entry(self, attraction: Attraction) -> bool:
        fee = (attraction.entrance_fee or "").strip().lower()
        if not fee or fee in {"free", "?", "0"}:
            return False
        return bool(re.search(r"\d", fee))

    def _get_new_attraction_booking_id(self) -> str:
        bookings = self._get_attraction_state().get("bookings", [])
        existing = {b.get("booking_id") for b in bookings}
        index = 1
        while True:
            booking_id = f"attraction_booking_{index}"
            if booking_id not in existing:
                return booking_id
            index += 1

    def _get_new_attraction_reference(self, booking_id: str) -> str:
        suffix = booking_id.split("_")[-1].zfill(3)
        return f"REF_ATTR_{suffix}"

    def _get_attraction_booking(self, booking_id: str) -> Dict[str, Any]:
        bookings = self._get_attraction_state().get("bookings", [])
        for booking in bookings:
            if booking.get("booking_id") == booking_id:
                return booking
        raise ValueError(f"Attraction booking {booking_id} not found")

    def _check_attraction_availability(
        self, attr_id: str, date: str, people: int
    ) -> Dict[str, Any]:
        resolved_id = self._resolve_attraction_id(attr_id)
        attraction = self._get_attraction(resolved_id)
        if people <= 0:
            raise ValueError("people must be a positive integer")

        self._ensure_date_format(date)

        reasons = []
        if (attraction.accepts_reservations or "").lower() != "yes":
            reasons.append("reservations_not_accepted")
        if not self._has_paid_entry(attraction):
            reasons.append("no_fee")

        return {
            "ok": len(reasons) == 0,
            "attraction_id": resolved_id,
            "date": date,
            "people": people,
            "reasons": reasons,
        }

    @is_tool(ToolType.READ)
    def attraction_search(
        self,
        attraction_id: Optional[str] = None,
        name: Optional[str] = None,
        area: Optional[str] = None,
        type: Optional[str] = None,
        accepts_reservations: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search attractions by static filters."""
        results = []
        for attr in self.db.attractions:
            if attraction_id and str(attr.id).lower() != str(attraction_id).lower():
                continue
            if name and (attr.name or "").lower() != name.lower():
                continue
            if area and (attr.area or "").lower() != area.lower():
                continue
            if type and (attr.type or "").lower() != type.lower():
                continue
            if accepts_reservations and (
                (attr.accepts_reservations or "").lower()
                != accepts_reservations.lower()
            ):
                continue
            results.append(attr.model_dump())
        return results

    @is_tool(ToolType.READ)
    def attraction_check_availability(
        self, attraction_id: str, date: str, people: int
    ) -> Dict[str, Any]:
        """Check attraction availability for a date."""
        return self._check_attraction_availability(attraction_id, date, int(people))

    @is_tool(ToolType.WRITE)
    def attraction_book(
        self,
        attraction_id: str,
        date: str,
        people: int,
        contact_name: str,
        contact_phone: str,
    ) -> Dict[str, Any]:
        """Book an attraction date."""
        self._require_contact(contact_name, contact_phone)

        availability = self._check_attraction_availability(
            attraction_id, date, int(people)
        )
        if not availability["ok"]:
            raise ValueError(
                f"Attraction not available: {availability['reasons']}"
            )

        booking_id = self._get_new_attraction_booking_id()
        reference = self._get_new_attraction_reference(booking_id)

        booking = {
            "booking_id": booking_id,
            "reference": reference,
            "attraction_id": availability["attraction_id"],
            "date": availability["date"],
            "people": int(people),
            "contact_name": contact_name,
            "contact_phone": contact_phone,
            "status": "booked",
        }
        self._get_attraction_state()["bookings"].append(booking)
        return booking

    @is_tool(ToolType.WRITE)
    def attraction_modify(
        self,
        booking_id: str,
        changes: Dict[str, Any],
        contact_name: str,
        contact_phone: str,
    ) -> Dict[str, Any]:
        """Modify an existing attraction booking."""
        booking = self._get_attraction_booking(booking_id)
        self._ensure_booking_contact(booking, contact_name, contact_phone)
        if booking.get("status") != "booked":
            raise ValueError("Only booked reservations can be modified")
        if "contact_name" in changes or "contact_phone" in changes:
            proposed_name = changes.get("contact_name", contact_name)
            proposed_phone = changes.get("contact_phone", contact_phone)
            if contact_key(proposed_name, proposed_phone) != contact_key(
                contact_name, contact_phone
            ):
                raise ValueError("Contact change is not allowed")

        new_attr_id = changes.get("attraction_id", booking["attraction_id"])
        new_date = changes.get("date", booking["date"])
        new_people = int(changes.get("people", booking["people"]))

        availability = self._check_attraction_availability(
            new_attr_id, new_date, new_people
        )
        if not availability["ok"]:
            raise ValueError(
                f"Attraction not available: {availability['reasons']}"
            )

        booking["attraction_id"] = availability["attraction_id"]
        booking["date"] = availability["date"]
        booking["people"] = int(new_people)
        booking["contact_name"] = contact_name
        booking["contact_phone"] = contact_phone

        return booking

    @is_tool(ToolType.WRITE)
    def attraction_cancel(
        self, booking_id: str, contact_name: str, contact_phone: str
    ) -> Dict[str, Any]:
        """Cancel an attraction booking."""
        booking = self._get_attraction_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError("Only booked reservations can be cancelled")
        self._ensure_booking_contact(booking, contact_name, contact_phone)

        booking["status"] = "cancelled"
        return booking

    @is_tool(ToolType.READ)
    def attraction_get_booking(
        self,
        booking_id: Optional[str] = None,
        contact_name: Optional[str] = None,
        contact_phone: Optional[str] = None,
    ) -> Any:
        """Get attraction booking(s) by id or contact."""
        if booking_id:
            return self._get_attraction_booking(booking_id)
        if not contact_name or not contact_phone:
            raise ValueError("booking_id or contact_name+contact_phone is required")
        target_key = contact_key(contact_name, contact_phone)
        return [
            booking
            for booking in self._get_attraction_state().get("bookings", [])
            if contact_key(
                booking.get("contact_name", ""), booking.get("contact_phone", "")
            )
            == target_key
        ]

    @is_tool(ToolType.READ)
    def attraction_list_bookings(
        self, contact_name: str, contact_phone: str
    ) -> List[Dict[str, Any]]:
        """List attraction bookings for a contact."""
        target_key = contact_key(contact_name, contact_phone)
        bookings = self._get_attraction_state().get("bookings", [])
        return [
            b
            for b in bookings
            if contact_key(b.get("contact_name", ""), b.get("contact_phone", ""))
            == target_key
        ]
