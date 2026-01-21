import math
from datetime import datetime
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import Contact, MultiWOZDB, Taxi
from tau2.domains.multiwoz.utils import (
    contact_key,
    add_contact_booking,
    set_contact_booking_status,
)


class TaxiTools(ToolKitBase):
    """Taxi tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _get_taxi_state(self) -> Dict[str, Any]:
        if not self.db.taxi_state:
            raise ValueError("Taxi state not loaded")
        if "bookings" not in self.db.taxi_state:
            self.db.taxi_state["bookings"] = []
        return self.db.taxi_state

    def _get_contact(self, contact_name: str, contact_phone: str) -> Contact:
        if not contact_name or not contact_phone:
            raise ValueError("contact_name and contact_phone are required for payment")
        key = contact_key(contact_name, contact_phone)
        if key not in self.db.contacts:
            raise ValueError(f"Contact {contact_name} {contact_phone} not found")
        return self.db.contacts[key]

    def _ensure_booking_contact(
        self, booking: Dict[str, Any], contact_name: str, contact_phone: str
    ) -> None:
        booking_key = contact_key(
            booking.get("contact_name", ""), booking.get("contact_phone", "")
        )
        provided_key = contact_key(contact_name, contact_phone)
        if booking_key != provided_key:
            raise ValueError("Contact does not match booking")

    def _get_allowed_taxi_ids(self) -> Optional[set]:
        state = self._get_taxi_state()
        allowed = state.get("allowed_taxi_ids")
        if not allowed:
            return None
        return {str(taxi_id) for taxi_id in allowed}

    def _get_taxi(self, taxi_id: str) -> Taxi:
        for taxi in self.db.taxis:
            if taxi.taxi_id == taxi_id:
                return taxi
        raise ValueError(f"Taxi {taxi_id} not found")

    def _parse_time_minutes(self, time_str: str) -> int:
        try:
            parsed = datetime.strptime(time_str, "%H:%M")
        except ValueError as exc:
            raise ValueError("time must be HH:MM") from exc
        return parsed.hour * 60 + parsed.minute

    def _resolve_place(self, place_id_or_name: str) -> Dict[str, Any]:
        candidates = []
        for hotel in self.db.hotels:
            candidates.append(
                {"id": str(hotel.id), "name": hotel.name, "location": hotel.location}
            )
        for rest in self.db.restaurants:
            candidates.append(
                {"id": str(rest.id), "name": rest.name, "location": rest.location}
            )
        for attr in self.db.attractions:
            candidates.append(
                {"id": str(attr.id), "name": attr.name, "location": attr.location}
            )
        for hosp in self.db.hospitals:
            candidates.append(
                {
                    "id": str(hosp.id),
                    "name": getattr(hosp, "department", None) or "hospital",
                    "location": getattr(hosp, "location", None),
                }
            )
        for police in self.db.police:
            candidates.append(
                {"id": str(police.id), "name": police.name, "location": police.location}
            )

        for item in candidates:
            if item["id"].lower() == str(place_id_or_name).lower():
                if not item.get("location"):
                    raise ValueError(f"Location missing for place {place_id_or_name}")
                return item

        matches = [
            item
            for item in candidates
            if item["name"] and item["name"].lower() == str(place_id_or_name).lower()
        ]
        if len(matches) == 1:
            if not matches[0].get("location"):
                raise ValueError(f"Location missing for place {place_id_or_name}")
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"Place name '{place_id_or_name}' is not unique")
        raise ValueError(f"Place {place_id_or_name} not found")

    def _haversine_km(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        radius_km = 6371.0
        phi1 = math.radians(lat1)
        phi2 = math.radians(lat2)
        delta_phi = math.radians(lat2 - lat1)
        delta_lambda = math.radians(lon2 - lon1)
        a = (
            math.sin(delta_phi / 2) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
        )
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
        return radius_km * c

    def _route_distance_km(self, pickup_place_id: str, dropoff_place_id: str) -> float:
        pickup = self._resolve_place(pickup_place_id)
        dropoff = self._resolve_place(dropoff_place_id)
        lat1, lon1 = pickup["location"]
        lat2, lon2 = dropoff["location"]
        return round(self._haversine_km(lat1, lon1, lat2, lon2), 2)

    def _ensure_shift(self, taxi_id: str, date: str, time: Optional[str]) -> None:
        state = self._get_taxi_state()
        shifts = state.get("driver_shifts", {}).get(taxi_id)
        if shifts is None or date not in shifts:
            raise ValueError(f"Taxi {taxi_id} not working on {date}")
        if time is None:
            return
        start = self._parse_time_minutes(shifts[date]["start"])
        end = self._parse_time_minutes(shifts[date]["end"])
        target = self._parse_time_minutes(time)
        if target < start or target > end:
            raise ValueError(f"Time {time} outside shift for taxi {taxi_id}")

    def _is_time_available(
        self, taxi_id: str, date: str, time: str, exclude_booking_id: Optional[str] = None
    ) -> bool:
        bookings = self._get_taxi_state().get("bookings", [])
        for booking in bookings:
            if booking.get("status") != "booked":
                continue
            if booking.get("taxi_id") != taxi_id:
                continue
            if booking.get("date") != date or booking.get("time") != time:
                continue
            if exclude_booking_id and booking.get("booking_id") == exclude_booking_id:
                continue
            return False
        return True

    def _require_contact(self, contact_name: str, contact_phone: str) -> None:
        if not contact_name or not contact_phone:
            raise ValueError("contact_name and contact_phone are required")

    def _estimate_fare(self, taxi: Taxi, distance_km: float) -> float:
        if taxi.base_fare is None or taxi.price_per_km is None:
            raise ValueError(f"Taxi {taxi.taxi_id} missing fare information")
        total = taxi.base_fare + taxi.price_per_km * distance_km
        return round(float(total), 2)

    def _get_new_taxi_booking_id(self) -> str:
        bookings = self._get_taxi_state().get("bookings", [])
        existing = {b.get("booking_id") for b in bookings}
        index = 1
        while True:
            booking_id = f"taxi_booking_{index}"
            if booking_id not in existing:
                return booking_id
            index += 1

    def _get_new_taxi_reference(self, booking_id: str) -> str:
        suffix = booking_id.split("_")[-1].zfill(3)
        return f"REF_TAXI_{suffix}"

    def _get_taxi_booking(self, booking_id: str) -> Dict[str, Any]:
        bookings = self._get_taxi_state().get("bookings", [])
        for booking in bookings:
            if booking.get("booking_id") == booking_id:
                return booking
        raise ValueError(f"Taxi booking {booking_id} not found")

    @is_tool(ToolType.READ)
    def taxi_search(
        self,
        pickup_place_id: str,
        dropoff_place_id: str,
        date: Optional[str] = None,
        time: Optional[str] = None,
        people: Optional[int] = None,
        car_type: Optional[str] = None,
        color: Optional[str] = None,
        accepts_reservations: Optional[str] = None,
        min_capacity: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Search taxis by filters and route.

        Args:
            pickup_place_id: Pickup place id or name.
            dropoff_place_id: Dropoff place id or name.
            date: Travel date (YYYY-MM-DD) for shift check.
            time: Pickup time (HH:MM) for shift availability.
            people: Party size.
            car_type: Filter by car type.
            color: Filter by color.
            accepts_reservations: Filter by reservation support.
            min_capacity: Minimum capacity filter.

        Returns:
            A list of taxi candidates without pricing information.

        Raises:
            ValueError: If inputs are invalid.
        """
        if people is not None and int(people) <= 0:
            raise ValueError("people must be a positive integer")
        distance_km = self._route_distance_km(pickup_place_id, dropoff_place_id)
        allowed_taxis = self._get_allowed_taxi_ids()
        results = []
        for taxi in self.db.taxis:
            if allowed_taxis and taxi.taxi_id not in allowed_taxis:
                continue
            if car_type and (taxi.car_type or "").lower() != car_type.lower():
                continue
            if color and (taxi.color or "").lower() != color.lower():
                continue
            if accepts_reservations and (
                (taxi.accepts_reservations or "").lower() != accepts_reservations.lower()
            ):
                continue
            if people is not None and taxi.capacity is not None:
                if taxi.capacity < int(people):
                    continue
            if min_capacity is not None and taxi.capacity is not None:
                if taxi.capacity < int(min_capacity):
                    continue
            if date:
                try:
                    self._ensure_shift(taxi.taxi_id, date, time)
                except ValueError:
                    continue
            if time and date:
                if not self._is_time_available(taxi.taxi_id, date, time):
                    continue
            if date and not time:
                try:
                    self._ensure_shift(taxi.taxi_id, date, None)
                except ValueError:
                    continue
            if date and (taxi.accepts_reservations or "").lower() != "yes":
                continue

            taxi_data = {
                "taxi_id": taxi.taxi_id,
                "car_type": taxi.car_type,
                "color": taxi.color,
                "phone": taxi.phone,
                "capacity": taxi.capacity,
                "accepts_reservations": taxi.accepts_reservations,
                "distance_km": distance_km,
            }
            results.append(taxi_data)
        return results

    @is_tool(ToolType.READ)
    def taxi_estimate_by_route(
        self,
        pickup_place_id: str,
        dropoff_place_id: str,
        taxi_id: Optional[str] = None,
        taxi_ids: Optional[List[str]] = None,
        people: Optional[int] = None,
        date: Optional[str] = None,
        time: Optional[str] = None,
        car_type: Optional[str] = None,
        color: Optional[str] = None,
        accepts_reservations: Optional[str] = None,
        min_capacity: Optional[int] = None,
        sort_order: Optional[str] = "asc",
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Estimate fare for a route.

        Args:
            pickup_place_id: Pickup place id or name.
            dropoff_place_id: Dropoff place id or name.
            taxi_id: Specific taxi id to price.
            taxi_ids: List of taxi ids to price in batch.
            people: Party size.
            date: Travel date (YYYY-MM-DD) for shift check.
            time: Pickup time (HH:MM) for shift availability.
            car_type: Filter by car type.
            color: Filter by color.
            accepts_reservations: Filter by reservation support.
            min_capacity: Minimum capacity filter.
            sort_order: asc or desc (only used for batch estimates).
            limit: Optional cap on number of batch estimates returned.

        Returns:
            A single estimate dict, or {"estimates": [...]} for batch pricing.

        Raises:
            ValueError: If inputs are invalid or taxi constraints fail.
        """
        if people is not None and int(people) <= 0:
            raise ValueError("people must be a positive integer")
        if taxi_id and taxi_ids:
            raise ValueError("taxi_id and taxi_ids cannot be used together")
        if taxi_ids is not None and not isinstance(taxi_ids, list):
            raise ValueError("taxi_ids must be a list")
        sort_order_value = sort_order.lower() if sort_order else "asc"
        if sort_order_value not in {"asc", "desc"}:
            raise ValueError("sort_order must be asc or desc")
        if limit is not None:
            try:
                limit_value = int(limit)
            except (TypeError, ValueError) as exc:
                raise ValueError("limit must be a positive integer") from exc
            if limit_value <= 0:
                raise ValueError("limit must be a positive integer")
        else:
            limit_value = None
        allowed_taxis = self._get_allowed_taxi_ids()
        distance_km = self._route_distance_km(pickup_place_id, dropoff_place_id)

        def estimate_for_taxi(taxi: Taxi) -> Dict[str, Any]:
            if allowed_taxis and taxi.taxi_id not in allowed_taxis:
                raise ValueError("Taxi is not available for this task")
            if people is not None and taxi.capacity is not None:
                if taxi.capacity < int(people):
                    raise ValueError("Taxi capacity is insufficient")
            if accepts_reservations and (
                (taxi.accepts_reservations or "").lower() != accepts_reservations.lower()
            ):
                raise ValueError("Taxi reservation preference mismatch")
            if car_type and (taxi.car_type or "").lower() != car_type.lower():
                raise ValueError("Taxi car_type does not match")
            if color and (taxi.color or "").lower() != color.lower():
                raise ValueError("Taxi color does not match")
            if min_capacity is not None and taxi.capacity is not None:
                if taxi.capacity < int(min_capacity):
                    raise ValueError("Taxi capacity below min_capacity")
            if date:
                self._ensure_shift(taxi.taxi_id, date, time)
                if time and not self._is_time_available(taxi.taxi_id, date, time):
                    raise ValueError("Taxi is not available at requested time")
            estimate = self._estimate_fare(taxi, distance_km)
            return {
                "taxi_id": taxi.taxi_id,
                "distance_km": distance_km,
                "estimated_fare": estimate,
            }

        if taxi_ids:
            estimates = []
            for tid in taxi_ids:
                taxi = self._get_taxi(tid)
                estimates.append(estimate_for_taxi(taxi))
            if sort_order_value == "asc":
                estimates.sort(
                    key=lambda item: (item["estimated_fare"], item["taxi_id"])
                )
            else:
                estimates.sort(
                    key=lambda item: (-item["estimated_fare"], item["taxi_id"])
                )
            if limit_value is not None:
                estimates = estimates[:limit_value]
            return {"estimates": estimates}

        if taxi_id:
            taxi = self._get_taxi(taxi_id)
            return estimate_for_taxi(taxi)

        candidates = self.taxi_search(
            pickup_place_id=pickup_place_id,
            dropoff_place_id=dropoff_place_id,
            date=date,
            time=time,
            people=people,
            car_type=car_type,
            color=color,
            accepts_reservations=accepts_reservations,
            min_capacity=min_capacity,
        )
        if not candidates:
            raise ValueError("No taxis available for route")
        estimates = []
        for candidate in candidates:
            taxi = self._get_taxi(candidate["taxi_id"])
            estimates.append(estimate_for_taxi(taxi))
        cheapest = min(estimates, key=lambda item: item["estimated_fare"])
        return cheapest

    @is_tool(ToolType.WRITE)
    def taxi_request(
        self,
        taxi_id: str,
        pickup_place_id: str,
        dropoff_place_id: str,
        date: str,
        time: str,
        people: int,
        pay_amount: float,
        contact_name: str,
        contact_phone: str,
    ) -> Dict[str, Any]:
        """
        Book a taxi ride.

        Args:
            taxi_id: Taxi id to book.
            pickup_place_id: Pickup place id or name.
            dropoff_place_id: Dropoff place id or name.
            date: Travel date (YYYY-MM-DD).
            time: Pickup time (HH:MM).
            people: Party size.
            pay_amount: Exact estimated fare.
            contact_name: Contact name for payment.
            contact_phone: Contact phone for payment.

        Returns:
            The created booking record.

        Raises:
            ValueError: If availability checks fail, payment does not match, or
                balance is insufficient.
        """
        if int(people) <= 0:
            raise ValueError("people must be a positive integer")
        self._require_contact(contact_name, contact_phone)
        contact = self._get_contact(contact_name, contact_phone)
        taxi = self._get_taxi(taxi_id)
        allowed_taxis = self._get_allowed_taxi_ids()
        if allowed_taxis and taxi.taxi_id not in allowed_taxis:
            raise ValueError("Taxi is not available for this task")
        if (taxi.accepts_reservations or "").lower() != "yes":
            raise ValueError("Taxi does not accept reservations")
        if taxi.capacity is not None and int(people) > taxi.capacity:
            raise ValueError("Taxi capacity is insufficient")

        self._ensure_shift(taxi_id, date, time)
        if not self._is_time_available(taxi_id, date, time):
            raise ValueError("Taxi is not available at requested time")

        distance_km = self._route_distance_km(pickup_place_id, dropoff_place_id)
        estimate = self._estimate_fare(taxi, distance_km)
        if round(float(pay_amount), 2) != estimate:
            raise ValueError(
                f"pay_amount {pay_amount} does not match estimated_fare {estimate}"
            )

        if contact.balance < estimate:
            raise ValueError(
                f"Insufficient balance: {contact.balance} < {estimate}"
            )
        contact.balance -= estimate

        booking_id = self._get_new_taxi_booking_id()
        reference = self._get_new_taxi_reference(booking_id)

        booking = {
            "booking_id": booking_id,
            "reference": reference,
            "taxi_id": taxi_id,
            "pickup_place_id": pickup_place_id,
            "dropoff_place_id": dropoff_place_id,
            "date": date,
            "time": time,
            "people": int(people),
            "distance_km": distance_km,
            "estimated_fare": estimate,
            "contact_name": contact_name,
            "contact_phone": contact_phone,
            "payment_history": [
                {"payment_id": f"payment_{booking_id}_1", "amount": estimate}
            ],
            "status": "booked",
        }
        self._get_taxi_state()["bookings"].append(booking)
        add_contact_booking(contact, "taxi", booking_id, "booked")
        return booking

    @is_tool(ToolType.WRITE)
    def taxi_modify(
        self,
        booking_id: str,
        changes: Dict[str, Any],
        contact_name: str,
        contact_phone: str,
        pay_amount: float,
    ) -> Dict[str, Any]:
        """
        Modify a taxi booking.

        Args:
            booking_id: Booking id to modify.
            changes: Fields to change (taxi_id/date/time/people/route).
            contact_name: Contact name for verification and payment.
            contact_phone: Contact phone for verification and payment.
            pay_amount: Additional charge if delta > 0, otherwise 0.

        Returns:
            The updated booking record.

        Raises:
            ValueError: If booking is not active, contact does not match, availability
                fails, or payment rules are violated.
        """
        booking = self._get_taxi_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        self._ensure_booking_contact(booking, contact_name, contact_phone)

        new_taxi_id = changes.get("taxi_id", booking["taxi_id"])
        new_pickup = changes.get("pickup_place_id", booking["pickup_place_id"])
        new_dropoff = changes.get("dropoff_place_id", booking["dropoff_place_id"])
        new_date = changes.get("date", booking["date"])
        new_time = changes.get("time", booking["time"])
        new_people = int(changes.get("people", booking["people"]))
        if new_people <= 0:
            raise ValueError("people must be a positive integer")

        new_contact_name = booking.get("contact_name")
        new_contact_phone = booking.get("contact_phone")
        if "contact_name" in changes or "contact_phone" in changes:
            proposed_name = changes.get("contact_name", new_contact_name)
            proposed_phone = changes.get("contact_phone", new_contact_phone)
            if contact_key(proposed_name, proposed_phone) != contact_key(
                contact_name, contact_phone
            ):
                raise ValueError("Contact change is not allowed")
            new_contact_name = proposed_name
            new_contact_phone = proposed_phone

        taxi = self._get_taxi(new_taxi_id)
        allowed_taxis = self._get_allowed_taxi_ids()
        if allowed_taxis and taxi.taxi_id not in allowed_taxis:
            raise ValueError("Taxi is not available for this task")
        if (taxi.accepts_reservations or "").lower() != "yes":
            raise ValueError("Taxi does not accept reservations")
        if taxi.capacity is not None and new_people > taxi.capacity:
            raise ValueError("Taxi capacity is insufficient")

        self._ensure_shift(new_taxi_id, new_date, new_time)
        if not self._is_time_available(
            new_taxi_id, new_date, new_time, exclude_booking_id=booking_id
        ):
            raise ValueError("Taxi is not available at requested time")

        distance_km = self._route_distance_km(new_pickup, new_dropoff)
        new_total = self._estimate_fare(taxi, distance_km)
        old_total = float(booking["estimated_fare"])
        delta = round(new_total - old_total, 2)

        if delta > 0 and round(float(pay_amount), 2) != delta:
            raise ValueError(
                f"pay_amount {pay_amount} does not match price delta {delta}"
            )
        if delta <= 0 and round(float(pay_amount), 2) != 0:
            raise ValueError(
                "pay_amount must be 0 when no additional charge is required"
            )

        contact = self._get_contact(contact_name, contact_phone)
        if delta > 0 and contact.balance < delta:
            raise ValueError(f"Insufficient balance: {contact.balance} < {delta}")

        if delta > 0:
            contact.balance -= delta
        elif delta < 0:
            contact.balance += abs(delta)

        if delta != 0:
            booking.setdefault("payment_history", []).append(
                {
                    "payment_id": f"payment_{booking_id}_{len(booking['payment_history']) + 1}",
                    "amount": delta,
                }
            )

        booking.update(
            {
                "taxi_id": new_taxi_id,
                "pickup_place_id": new_pickup,
                "dropoff_place_id": new_dropoff,
                "date": new_date,
                "time": new_time,
                "people": new_people,
                "distance_km": distance_km,
                "estimated_fare": new_total,
                "contact_name": new_contact_name,
                "contact_phone": new_contact_phone,
            }
        )
        return booking

    @is_tool(ToolType.WRITE)
    def taxi_cancel(
        self, booking_id: str, contact_name: str, contact_phone: str
    ) -> Dict[str, Any]:
        """
        Cancel a taxi booking and refund balance.

        Args:
            booking_id: Booking id to cancel.
            contact_name: Contact name for verification.
            contact_phone: Contact phone for verification.

        Returns:
            The cancelled booking record.

        Raises:
            ValueError: If booking is not active or contact does not match.
        """
        booking = self._get_taxi_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")

        self._ensure_booking_contact(booking, contact_name, contact_phone)
        contact = self._get_contact(contact_name, contact_phone)
        refund_amount = float(booking["estimated_fare"])
        contact.balance += refund_amount
        set_contact_booking_status(contact, booking_id, "cancelled")

        booking.setdefault("payment_history", []).append(
            {
                "payment_id": f"payment_{booking_id}_{len(booking['payment_history']) + 1}",
                "amount": -refund_amount,
            }
        )
        booking["status"] = "cancelled"
        return booking

    @is_tool(ToolType.READ)
    def taxi_get_booking(
        self,
        booking_id: Optional[str] = None,
        contact_name: Optional[str] = None,
        contact_phone: Optional[str] = None,
    ) -> Any:
        """
        Get taxi booking(s) by id or contact.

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
            return self._get_taxi_booking(booking_id)
        if not contact_name or not contact_phone:
            raise ValueError("booking_id or contact_name+contact_phone is required")
        target_key = contact_key(contact_name, contact_phone)
        return [
            booking
            for booking in self._get_taxi_state().get("bookings", [])
            if contact_key(
                booking.get("contact_name", ""), booking.get("contact_phone", "")
            )
            == target_key
        ]

    @is_tool(ToolType.READ)
    def taxi_list_bookings(
        self, contact_name: str, contact_phone: str
    ) -> List[Dict[str, Any]]:
        """
        List taxi bookings for a contact.

        Args:
            contact_name: Contact name for lookup.
            contact_phone: Contact phone for lookup.

        Returns:
            A list of bookings for the contact (possibly empty).
        """
        target_key = contact_key(contact_name, contact_phone)
        bookings = []
        for booking in self._get_taxi_state().get("bookings", []):
            booking_key = contact_key(
                booking.get("contact_name", ""), booking.get("contact_phone", "")
            )
            if booking_key == target_key:
                bookings.append(booking)
        return bookings
