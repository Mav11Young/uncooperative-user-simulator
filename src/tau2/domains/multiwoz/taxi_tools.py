import math
from datetime import datetime
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import MultiWOZDB, Taxi


class TaxiTools(ToolKitBase):
    """Taxi tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _get_taxi_state(self) -> Dict[str, Any]:
        if not self.db.taxi_state:
            raise ValueError("Taxi state not loaded")
        if "bookings" not in self.db.taxi_state:
            self.db.taxi_state["bookings"] = []
        return self.db.taxi_state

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

    def _require_contact(
        self, contact_name: Optional[str], contact_phone: Optional[str]
    ) -> tuple[Optional[str], Optional[str]]:
        if not contact_name and not contact_phone:
            raise ValueError("contact_name or contact_phone is required")
        return contact_name, contact_phone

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
        max_fare: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Search taxis by filters and route."""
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

            estimate = self._estimate_fare(taxi, distance_km)
            if max_fare is not None and estimate > float(max_fare):
                continue

            taxi_data = {
                "taxi_id": taxi.taxi_id,
                "car_type": taxi.car_type,
                "color": taxi.color,
                "phone": taxi.phone,
                "capacity": taxi.capacity,
                "accepts_reservations": taxi.accepts_reservations,
                "base_fare": taxi.base_fare,
                "price_per_km": taxi.price_per_km,
                "distance_km": distance_km,
                "estimated_fare": estimate,
            }
            results.append(taxi_data)
        return results

    @is_tool(ToolType.READ)
    def taxi_estimate_by_route(
        self,
        pickup_place_id: str,
        dropoff_place_id: str,
        taxi_id: Optional[str] = None,
        people: Optional[int] = None,
        date: Optional[str] = None,
        time: Optional[str] = None,
        car_type: Optional[str] = None,
        color: Optional[str] = None,
        accepts_reservations: Optional[str] = None,
        min_capacity: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Estimate fare for a route. Returns the cheapest matching taxi if no taxi_id is provided."""
        allowed_taxis = self._get_allowed_taxi_ids()
        if taxi_id:
            taxi = self._get_taxi(taxi_id)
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

            distance_km = self._route_distance_km(pickup_place_id, dropoff_place_id)
            estimate = self._estimate_fare(taxi, distance_km)
            return {
                "taxi_id": taxi.taxi_id,
                "distance_km": distance_km,
                "estimated_fare": estimate,
            }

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
        cheapest = min(candidates, key=lambda item: item["estimated_fare"])
        return {
            "taxi_id": cheapest["taxi_id"],
            "distance_km": cheapest["distance_km"],
            "estimated_fare": cheapest["estimated_fare"],
        }

    @is_tool(ToolType.WRITE)
    def taxi_request(
        self,
        taxi_id: str,
        pickup_place_id: str,
        dropoff_place_id: str,
        date: str,
        time: str,
        people: int,
        user_id: str,
        pay_amount: float,
        contact_name: Optional[str] = None,
        contact_phone: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Book a taxi ride."""
        contact_name, contact_phone = self._require_contact(
            contact_name, contact_phone
        )
        if contact_name:
            contact_phone = None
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

        user = self._get_user(user_id)
        if user.balance < estimate:
            raise ValueError(f"Insufficient balance: {user.balance} < {estimate}")
        user.balance -= estimate

        booking_id = self._get_new_taxi_booking_id()
        reference = self._get_new_taxi_reference(booking_id)

        booking = {
            "booking_id": booking_id,
            "reference": reference,
            "user_id": user_id,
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
        if booking_id not in user.bookings:
            user.bookings.append(booking_id)
        return booking

    @is_tool(ToolType.WRITE)
    def taxi_modify(
        self,
        booking_id: str,
        changes: Dict[str, Any],
        user_id: str,
        pay_amount: float,
    ) -> Dict[str, Any]:
        """Modify a taxi booking."""
        booking = self._get_taxi_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        if booking.get("user_id") != user_id:
            raise ValueError(f"Booking {booking_id} does not belong to {user_id}")

        new_taxi_id = changes.get("taxi_id", booking["taxi_id"])
        new_pickup = changes.get("pickup_place_id", booking["pickup_place_id"])
        new_dropoff = changes.get("dropoff_place_id", booking["dropoff_place_id"])
        new_date = changes.get("date", booking["date"])
        new_time = changes.get("time", booking["time"])
        new_people = int(changes.get("people", booking["people"]))

        new_contact_name = (
            changes["contact_name"]
            if "contact_name" in changes
            else booking.get("contact_name")
        )
        new_contact_phone = (
            changes["contact_phone"]
            if "contact_phone" in changes
            else booking.get("contact_phone")
        )
        self._require_contact(new_contact_name, new_contact_phone)
        if new_contact_name:
            new_contact_phone = None

        taxi = self._get_taxi(new_taxi_id)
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

        if round(float(pay_amount), 2) != delta:
            raise ValueError(
                f"pay_amount {pay_amount} does not match price delta {delta}"
            )

        user = self._get_user(user_id)
        if delta > 0 and user.balance < delta:
            raise ValueError(f"Insufficient balance: {user.balance} < {delta}")

        if delta > 0:
            user.balance -= delta
        elif delta < 0:
            user.balance += abs(delta)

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
    def taxi_cancel(self, booking_id: str) -> Dict[str, Any]:
        """Cancel a taxi booking and refund balance."""
        booking = self._get_taxi_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")

        user = self._get_user(booking["user_id"])
        refund_amount = float(booking["estimated_fare"])
        user.balance += refund_amount

        booking.setdefault("payment_history", []).append(
            {
                "payment_id": f"payment_{booking_id}_{len(booking['payment_history']) + 1}",
                "amount": -refund_amount,
            }
        )
        booking["status"] = "cancelled"
        return booking

    @is_tool(ToolType.READ)
    def taxi_get_booking(self, booking_id: str) -> Dict[str, Any]:
        """Get taxi booking details."""
        return self._get_taxi_booking(booking_id)

    @is_tool(ToolType.READ)
    def taxi_list_bookings(self, user_id: str) -> List[Dict[str, Any]]:
        """List taxi bookings for a user."""
        user = self._get_user(user_id)
        booking_ids = set(user.bookings)
        bookings = []
        for booking in self._get_taxi_state().get("bookings", []):
            if booking.get("booking_id") in booking_ids:
                bookings.append(booking)
        return bookings
