from datetime import datetime
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import MultiWOZDB, Restaurant
from tau2.domains.multiwoz.utils import (
    contact_key,
    add_contact_booking,
    set_contact_booking_status,
)


class RestaurantTools(ToolKitBase):
    """Restaurant tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _get_restaurant_state(self) -> Dict[str, Any]:
        if not self.db.restaurant_state:
            raise ValueError("Restaurant state not loaded")
        if "bookings" not in self.db.restaurant_state:
            self.db.restaurant_state["bookings"] = []
        return self.db.restaurant_state

    def _resolve_restaurant_id(self, rest_id_or_name: str) -> str:
        for rest in self.db.restaurants:
            if str(rest.id).lower() == str(rest_id_or_name).lower():
                return str(rest.id)
        matches = [
            rest
            for rest in self.db.restaurants
            if (rest.name or "").lower() == str(rest_id_or_name).lower()
        ]
        if len(matches) == 1:
            return str(matches[0].id)
        if len(matches) > 1:
            raise ValueError(f"Restaurant name '{rest_id_or_name}' is not unique")
        raise ValueError(f"Restaurant {rest_id_or_name} not found")

    def _get_restaurant(self, rest_id: str) -> Restaurant:
        resolved_id = self._resolve_restaurant_id(rest_id)
        for rest in self.db.restaurants:
            if str(rest.id) == resolved_id:
                return rest
        raise ValueError(f"Restaurant {rest_id} not found")

    def _parse_time_minutes(self, time_str: str) -> int:
        try:
            parsed = datetime.strptime(time_str, "%H:%M")
        except ValueError as exc:
            raise ValueError("time must be HH:MM") from exc
        return parsed.hour * 60 + parsed.minute

    def _ensure_date_in_range(self, date: str) -> str:
        state = self._get_restaurant_state()
        date_range = state.get("date_range", {})
        start = date_range.get("start_date")
        end = date_range.get("end_date")
        if not start or not end:
            raise ValueError("Restaurant state date_range is missing")
        if date < start or date > end:
            raise ValueError(
                f"Date {date} outside state range {start}..{end}"
            )
        calendar = state.get("calendar", {})
        if date not in calendar:
            raise ValueError(f"Date {date} not found in restaurant calendar")
        return calendar[date]

    def _get_day_type(self, date: str) -> str:
        weekday = self._ensure_date_in_range(date)
        if weekday in {"saturday", "sunday"}:
            return "weekend"
        return "weekday"

    def _time_in_open_hours(self, time_minutes: int, intervals: List[Dict[str, str]]) -> bool:
        for interval in intervals:
            start = self._parse_time_minutes(interval["start"])
            end = self._parse_time_minutes(interval["end"])
            if start <= time_minutes <= end:
                return True
        return False

    def _get_slot(self, time_minutes: int) -> str:
        return "lunch" if time_minutes < 16 * 60 else "dinner"

    def _get_table_inventory(self, rest_id: str, date: str, slot: str) -> Dict[str, int]:
        state = self._get_restaurant_state()
        table_inventory = state.get("table_inventory", {})
        if rest_id not in table_inventory:
            raise ValueError(f"No table inventory found for restaurant {rest_id}")
        if date not in table_inventory[rest_id]:
            raise ValueError(f"Date {date} not found in table inventory for {rest_id}")
        if slot not in table_inventory[rest_id][date]:
            raise ValueError(
                f"Slot {slot} not found in table inventory for {rest_id} on {date}"
            )
        return table_inventory[rest_id][date][slot]

    def _select_table_type(
        self, rest: Restaurant, people: int, inventory: Dict[str, int]
    ) -> Optional[int]:
        if not rest.table_types:
            raise ValueError(f"Restaurant {rest.id} missing table_types")
        table_types = sorted(int(t) for t in rest.table_types)
        for table_type in table_types:
            if table_type >= people:
                key = f"tables_{table_type}"
                if int(inventory.get(key, 0)) > 0:
                    return table_type
        return None

    def _get_new_restaurant_booking_id(self) -> str:
        bookings = self._get_restaurant_state().get("bookings", [])
        existing = {b.get("booking_id") for b in bookings}
        index = 1
        while True:
            booking_id = f"restaurant_booking_{index}"
            if booking_id not in existing:
                return booking_id
            index += 1

    def _get_new_restaurant_reference(self, booking_id: str) -> str:
        suffix = booking_id.split("_")[-1].zfill(3)
        return f"REF_REST_{suffix}"

    def _apply_table_delta(
        self,
        rest_id: str,
        date: str,
        slot: str,
        table_type: int,
        delta: int,
    ) -> None:
        inventory = self._get_table_inventory(rest_id, date, slot)
        key = f"tables_{table_type}"
        if key not in inventory:
            raise ValueError(
                f"Table type {table_type} not found in inventory for {rest_id}"
            )
        new_value = inventory[key] + delta
        if new_value < 0:
            raise ValueError(
                f"Inventory would go negative for {rest_id} {key} on {date} {slot}"
            )
        inventory[key] = new_value

    def _require_contact(
        self, contact_name: Optional[str], contact_phone: Optional[str]
    ) -> tuple[str, str]:
        if not contact_name or not contact_phone:
            raise ValueError("contact_name and contact_phone are required")
        return contact_name, contact_phone

    def _contact_matches(
        self,
        booking: Dict[str, Any],
        contact_name: Optional[str],
        contact_phone: Optional[str],
    ) -> bool:
        if not contact_name or not contact_phone:
            return False
        booking_key = contact_key(
            booking.get("contact_name", ""), booking.get("contact_phone", "")
        )
        provided_key = contact_key(contact_name, contact_phone)
        return booking_key == provided_key

    def _get_restaurant_booking(self, booking_id: str) -> Dict[str, Any]:
        bookings = self._get_restaurant_state().get("bookings", [])
        for booking in bookings:
            if booking.get("booking_id") == booking_id:
                return booking
        raise ValueError(f"Restaurant booking {booking_id} not found")

    def _check_availability(
        self, rest_id: str, date: str, time: str, people: int
    ) -> Dict[str, Any]:
        resolved_id = self._resolve_restaurant_id(rest_id)
        rest = self._get_restaurant(resolved_id)
        if people <= 0:
            raise ValueError("people must be a positive integer")

        time_minutes = self._parse_time_minutes(time)
        day_type = self._get_day_type(date)
        open_hours = rest.open_hours or {}
        intervals = open_hours.get(day_type)
        if not intervals:
            raise ValueError(f"Open hours missing for restaurant {resolved_id}")

        slot = self._get_slot(time_minutes)
        inventory = self._get_table_inventory(resolved_id, date, slot)

        reasons = []
        if (rest.accepts_reservations or "").lower() != "yes":
            reasons.append("reservations_not_accepted")
        if not self._time_in_open_hours(time_minutes, intervals):
            reasons.append("outside_open_hours")

        table_type = None
        if not reasons:
            table_type = self._select_table_type(rest, people, inventory)
            if table_type is None:
                reasons.append("no_table_available")

        return {
            "ok": len(reasons) == 0,
            "rest_id": resolved_id,
            "date": date,
            "time": time,
            "slot": slot,
            "people": people,
            "table_type": table_type,
            "available_tables": dict(inventory),
            "reasons": reasons,
        }

    @is_tool(ToolType.READ)
    def restaurant_search(
        self,
        rest_id: Optional[str] = None,
        name: Optional[str] = None,
        area: Optional[str] = None,
        food: Optional[str] = None,
        pricerange: Optional[str] = None,
        accepts_reservations: Optional[str] = None,
        date: Optional[str] = None,
        time: Optional[str] = None,
        people: Optional[int] = None,
        available_only: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """
        Search restaurants by static filters with optional availability checks.

        Args:
            rest_id: Restaurant id to filter by.
            name: Restaurant name filter.
            area: Area filter.
            food: Cuisine filter.
            pricerange: Price range filter.
            accepts_reservations: Whether reservations are accepted.
            date: Date for availability check (YYYY-MM-DD).
            time: Time for availability check (HH:MM).
            people: Party size for availability check.
            available_only: If true, only return restaurants with availability.

        Returns:
            A list of restaurant records. When availability is checked, each
            result includes availability_ok, availability_reasons, slot, table_type.

        Raises:
            ValueError: If availability filtering is requested without date/time/people.
        """
        use_availability = any(
            value is not None for value in [date, time, people, available_only]
        )
        if use_availability and (date is None or time is None or people is None):
            raise ValueError(
                "date, time, and people are required for availability filtering"
            )

        results = []
        for rest in self.db.restaurants:
            if rest_id and str(rest.id).lower() != str(rest_id).lower():
                continue
            if name and (rest.name or "").lower() != name.lower():
                continue
            if area and (rest.area or "").lower() != area.lower():
                continue
            if food and (rest.food or "").lower() != food.lower():
                continue
            if pricerange and (rest.pricerange or "").lower() != pricerange.lower():
                continue
            if accepts_reservations and (
                (rest.accepts_reservations or "").lower()
                != accepts_reservations.lower()
            ):
                continue

            rest_data = rest.model_dump()
            if use_availability:
                availability = self._check_availability(
                    str(rest.id), date, time, int(people)
                )
                if available_only and not availability["ok"]:
                    continue
                rest_data["availability_ok"] = availability["ok"]
                rest_data["availability_reasons"] = availability["reasons"]
                rest_data["availability_slot"] = availability["slot"]
                rest_data["availability_table_type"] = availability["table_type"]

            results.append(rest_data)
        return results

    @is_tool(ToolType.READ)
    def restaurant_check_availability(
        self, rest_id: str, date: str, time: str, people: int
    ) -> Dict[str, Any]:
        """
        Check restaurant availability for a given time and party size.

        Args:
            rest_id: Restaurant id or unique name.
            date: Reservation date (YYYY-MM-DD).
            time: Reservation time (HH:MM).
            people: Party size.

        Returns:
            Availability result with reasons if unavailable.

        Raises:
            ValueError: If inputs are invalid.
        """
        return self._check_availability(rest_id, date, time, int(people))

    @is_tool(ToolType.WRITE)
    def restaurant_book(
        self,
        rest_id: str,
        date: str,
        time: str,
        people: int,
        contact_name: str,
        contact_phone: str,
        special_requests: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Book a restaurant and reserve a table.

        Args:
            rest_id: Restaurant id or unique name.
            date: Reservation date (YYYY-MM-DD).
            time: Reservation time (HH:MM).
            people: Party size.
            contact_name: Contact name.
            contact_phone: Contact phone.
            special_requests: Optional special requests.

        Returns:
            The created booking record.

        Raises:
            ValueError: If availability checks fail or contact info is missing.
        """
        contact_name, contact_phone = self._require_contact(
            contact_name, contact_phone
        )

        availability = self._check_availability(rest_id, date, time, int(people))
        if not availability["ok"]:
            raise ValueError(
                f"Restaurant not available: {availability['reasons']}"
            )

        booking_id = self._get_new_restaurant_booking_id()
        reference = self._get_new_restaurant_reference(booking_id)

        self._apply_table_delta(
            availability["rest_id"],
            availability["date"],
            availability["slot"],
            availability["table_type"],
            delta=-1,
        )

        booking = {
            "booking_id": booking_id,
            "reference": reference,
            "rest_id": availability["rest_id"],
            "date": availability["date"],
            "time": availability["time"],
            "slot": availability["slot"],
            "people": availability["people"],
            "table_type": availability["table_type"],
            "contact_name": contact_name,
            "contact_phone": contact_phone,
            "special_requests": special_requests,
            "status": "booked",
        }
        self._get_restaurant_state()["bookings"].append(booking)
        contact = self.db.contacts.get(contact_key(contact_name, contact_phone))
        if contact is not None:
            add_contact_booking(contact, "restaurant", booking_id, "booked")
        return booking

    @is_tool(ToolType.WRITE)
    def restaurant_modify(
        self,
        booking_id: str,
        changes: Dict[str, Any],
        contact_name: str,
        contact_phone: str,
    ) -> Dict[str, Any]:
        """
        Modify an existing restaurant booking.

        Args:
            booking_id: Booking id to modify.
            changes: Fields to change (rest_id/date/time/people/special_requests).
            contact_name: Contact name for verification.
            contact_phone: Contact phone for verification.

        Returns:
            The updated booking record.

        Raises:
            ValueError: If booking is not active, contact does not match, or
                availability checks fail.
        """
        booking = self._get_restaurant_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        if not self._contact_matches(booking, contact_name, contact_phone):
            raise ValueError("Contact does not match booking")

        current_rest_id = booking["rest_id"]
        current_date = booking["date"]
        current_slot = booking["slot"]
        current_table_type = booking["table_type"]

        released = False
        try:
            self._apply_table_delta(
                current_rest_id,
                current_date,
                current_slot,
                current_table_type,
                delta=1,
            )
            released = True

            new_rest_id = changes.get("rest_id", changes.get("restaurant_id"))
            if new_rest_id is None:
                new_rest_id = current_rest_id
            new_date = changes.get("date", current_date)
            new_time = changes.get("time", booking["time"])
            new_people = int(changes.get("people", booking["people"]))

            new_contact_name = booking.get("contact_name")
            new_contact_phone = booking.get("contact_phone")
            if "contact_name" in changes or "contact_phone" in changes:
                proposed_name = changes.get("contact_name", new_contact_name)
                proposed_phone = changes.get("contact_phone", new_contact_phone)
                if not self._contact_matches(
                    booking, proposed_name, proposed_phone
                ):
                    raise ValueError("Contact change is not allowed")
                new_contact_name = proposed_name
                new_contact_phone = proposed_phone
            self._require_contact(new_contact_name, new_contact_phone)

            availability = self._check_availability(
                new_rest_id, new_date, new_time, new_people
            )
            if not availability["ok"]:
                raise ValueError(
                    f"Restaurant not available: {availability['reasons']}"
                )

            self._apply_table_delta(
                availability["rest_id"],
                availability["date"],
                availability["slot"],
                availability["table_type"],
                delta=-1,
            )

            booking.update(
                {
                    "rest_id": availability["rest_id"],
                    "date": availability["date"],
                    "time": availability["time"],
                    "slot": availability["slot"],
                    "people": availability["people"],
                    "table_type": availability["table_type"],
                    "contact_name": new_contact_name,
                    "contact_phone": new_contact_phone,
                    "special_requests": changes.get(
                        "special_requests", booking.get("special_requests")
                    ),
                }
            )
            return booking
        except Exception:
            if released:
                self._apply_table_delta(
                    current_rest_id,
                    current_date,
                    current_slot,
                    current_table_type,
                    delta=-1,
                )
            raise

    @is_tool(ToolType.WRITE)
    def restaurant_cancel(
        self, booking_id: str, contact_name: str, contact_phone: str
    ) -> Dict[str, Any]:
        """
        Cancel a restaurant booking and release the table.

        Args:
            booking_id: Booking id to cancel.
            contact_name: Contact name for verification.
            contact_phone: Contact phone for verification.

        Returns:
            The cancelled booking record.

        Raises:
            ValueError: If booking is not active or contact does not match.
        """
        booking = self._get_restaurant_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        if not self._contact_matches(booking, contact_name, contact_phone):
            raise ValueError("Contact does not match booking")

        self._apply_table_delta(
            booking["rest_id"],
            booking["date"],
            booking["slot"],
            booking["table_type"],
            delta=1,
        )
        booking["status"] = "cancelled"
        contact = self.db.contacts.get(contact_key(contact_name, contact_phone))
        if contact is not None:
            set_contact_booking_status(contact, booking_id, "cancelled")
        return booking

    @is_tool(ToolType.READ)
    def restaurant_get_booking(
        self,
        booking_id: Optional[str] = None,
        contact_name: Optional[str] = None,
        contact_phone: Optional[str] = None,
    ) -> Any:
        """
        Get restaurant booking(s) by id or contact.

        Args:
            booking_id: Booking id to fetch.
            contact_name: Contact name for lookup.
            contact_phone: Contact phone for lookup.

        Returns:
            A booking record if booking_id is provided; otherwise a list of
            bookings for the contact (possibly empty).

        Raises:
            ValueError: If neither booking_id nor contact_name+contact_phone is provided.
        """
        if booking_id:
            return self._get_restaurant_booking(booking_id)
        if not contact_name or not contact_phone:
            raise ValueError("booking_id or contact_name+contact_phone is required")
        target_key = contact_key(contact_name, contact_phone)
        return [
            booking
            for booking in self._get_restaurant_state().get("bookings", [])
            if contact_key(
                booking.get("contact_name", ""), booking.get("contact_phone", "")
            )
            == target_key
        ]

    @is_tool(ToolType.READ)
    def restaurant_list_bookings(
        self, contact_name: str, contact_phone: str
    ) -> List[Dict[str, Any]]:
        """
        List restaurant bookings by contact info.

        Args:
            contact_name: Contact name for lookup.
            contact_phone: Contact phone for lookup.

        Returns:
            A list of bookings for the contact (possibly empty).
        """
        target_key = contact_key(contact_name, contact_phone)
        return [
            booking
            for booking in self._get_restaurant_state().get("bookings", [])
            if contact_key(
                booking.get("contact_name", ""), booking.get("contact_phone", "")
            )
            == target_key
        ]
