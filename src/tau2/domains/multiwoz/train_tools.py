import re
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import Contact, MultiWOZDB, Train
from tau2.domains.multiwoz.utils import (
    contact_key,
    add_contact_booking,
    set_contact_booking_status,
)


class TrainTools(ToolKitBase):
    """Train tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _get_train_state(self) -> Dict[str, Any]:
        if not self.db.train_state:
            raise ValueError("Train state not loaded")
        if "bookings" not in self.db.train_state:
            self.db.train_state["bookings"] = []
        return self.db.train_state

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

    def _get_train(self, train_id: str) -> Train:
        for train in self.db.trains:
            if train.trainID == train_id:
                return train
        raise ValueError(f"Train {train_id} not found")

    def _normalize_train_class(self, train_class: Optional[str]) -> Optional[str]:
        if train_class is None:
            return None
        return str(train_class).lower()

    def _normalize_seat_preference(
        self, seat_preference: Optional[str]
    ) -> Optional[str]:
        if seat_preference is None:
            return None
        pref = str(seat_preference)
        lower = pref.lower()
        if lower in {"window", "aisle", "any"}:
            return lower
        if len(pref) == 1:
            return pref.upper()
        return pref

    def _normalize_seat_requests(
        self, seat_requests: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, int]]:
        if seat_requests is None:
            return None
        if not isinstance(seat_requests, dict):
            raise ValueError("seat_requests must be a mapping of seat->count")
        normalized: Dict[str, int] = {}
        for seat, count in seat_requests.items():
            seat_key = str(seat).strip().upper()
            if not seat_key:
                raise ValueError("seat_requests contains empty seat value")
            if len(seat_key) != 1:
                raise ValueError("seat_requests seat must be a single letter")
            try:
                count_int = int(count)
            except (TypeError, ValueError) as exc:
                raise ValueError("seat_requests counts must be integers") from exc
            if count_int <= 0:
                raise ValueError("seat_requests counts must be positive")
            normalized[seat_key] = normalized.get(seat_key, 0) + count_int
        if not normalized:
            raise ValueError("seat_requests must not be empty")
        return normalized

    def _parse_train_time_minutes(self, time_str: str) -> int:
        parts = str(time_str).split(":")
        if len(parts) != 2:
            raise ValueError("time must be HH:MM")
        try:
            hours = int(parts[0])
            minutes = int(parts[1])
        except ValueError as exc:
            raise ValueError("time must be HH:MM") from exc
        if hours < 0 or hours > 24 or minutes < 0 or minutes > 59:
            raise ValueError("time must be HH:MM")
        return hours * 60 + minutes

    def _date_to_weekday(self, date: str) -> str:
        state = self._get_train_state()
        calendar = state.get("calendar", {})
        if date not in calendar:
            raise ValueError(f"Date {date} not found in train calendar")
        return calendar[date]

    def _ensure_date_in_range(self, date: str) -> None:
        state = self._get_train_state()
        date_range = state.get("date_range", {})
        start = date_range.get("start_date")
        end = date_range.get("end_date")
        if not start or not end:
            raise ValueError("Train state date_range is missing")
        if date < start or date > end:
            raise ValueError(f"Date {date} outside state range {start}..{end}")

    def _parse_price(self, price_text: Optional[str]) -> float:
        if not price_text:
            raise ValueError("Train price is missing")
        match = re.search(r"\d+(?:\.\d+)?", price_text)
        if not match:
            raise ValueError(f"Unable to parse price from '{price_text}'")
        return float(match.group(0))

    def _time_ok(
        self,
        train: Train,
        leave_after_minutes: Optional[int],
        arrive_by_minutes: Optional[int],
    ) -> bool:
        if leave_after_minutes is not None:
            if not train.leaveAt:
                return False
            if self._parse_train_time_minutes(train.leaveAt) < leave_after_minutes:
                return False
        if arrive_by_minutes is not None:
            if not train.arriveBy:
                return False
            if self._parse_train_time_minutes(train.arriveBy) > arrive_by_minutes:
                return False
        return True

    def _get_new_train_booking_id(self) -> str:
        bookings = self._get_train_state().get("bookings", [])
        existing = {b.get("booking_id") for b in bookings}
        index = 1
        while True:
            booking_id = f"train_booking_{index}"
            if booking_id not in existing:
                return booking_id
            index += 1

    def _get_new_train_reference(self, booking_id: str) -> str:
        suffix = booking_id.split("_")[-1].zfill(3)
        return f"REF_TRAIN_{suffix}"

    def _seat_pool(self, inventory: Dict[str, Any], seat_order: List[str]) -> List[str]:
        pool = []
        for seat in seat_order:
            count = int(inventory.get(seat, 0))
            pool.extend([seat] * count)
        return pool

    def _get_preferred_seats(
        self, train_class: str, seat_preference: Optional[str]
    ) -> List[str]:
        state = self._get_train_state()
        seat_map = state.get("seat_map_by_class", {}).get(train_class, {})
        seat_positions = state.get("seat_positions_by_class", {}).get(train_class, [])
        if seat_preference is None or seat_preference == "any":
            return list(seat_positions)
        pref = seat_preference.upper()
        if pref in seat_positions:
            return [pref]
        if seat_preference in {"window", "aisle"}:
            preferred = []
            for seat in seat_positions:
                position = str(seat_map.get(seat, "")).lower()
                if seat_preference in position:
                    preferred.append(seat)
            return preferred
        raise ValueError("seat_preference must be window, aisle, any, or seat letter")

    def _assign_seats(
        self,
        train_id: str,
        date: str,
        train_class: str,
        people: int,
        seat_preference: Optional[str],
        seat_requests: Optional[Dict[str, int]] = None,
    ) -> Dict[str, Any]:
        state = self._get_train_state()
        inventory = (
            state.get("seat_inventory", {})
            .get(train_id, {})
            .get(date, {})
            .get(train_class)
        )
        if inventory is None:
            raise ValueError(
                f"No seat inventory for {train_id} {date} {train_class}"
            )
        seat_order = state.get("seat_positions_by_class", {}).get(train_class, [])
        if not seat_order:
            raise ValueError(f"No seat positions for class {train_class}")

        if seat_requests is not None:
            requested_total = sum(seat_requests.values())
            if requested_total != people:
                raise ValueError("people must match total seat_requests")
            for seat, count in seat_requests.items():
                if seat not in inventory:
                    raise ValueError(f"Seat {seat} not found for class {train_class}")
                if inventory.get(seat, 0) < count:
                    return {
                        "ok": False,
                        "assigned_seats": [],
                        "preference_satisfied": False,
                        "available_by_seat": dict(inventory),
                        "reasons": ["insufficient_requested_seats"],
                    }
            assigned = []
            for seat, count in seat_requests.items():
                assigned.extend([seat] * count)
            return {
                "ok": True,
                "assigned_seats": assigned,
                "preference_satisfied": True,
                "available_by_seat": dict(inventory),
                "reasons": [],
            }

        preferred_seats = self._get_preferred_seats(train_class, seat_preference)
        preferred_pool = self._seat_pool(inventory, preferred_seats)
        any_pool = self._seat_pool(inventory, list(seat_order))

        if len(any_pool) < people:
            return {
                "ok": False,
                "assigned_seats": [],
                "preference_satisfied": False,
                "available_by_seat": dict(inventory),
                "reasons": ["insufficient_seats"],
            }

        if seat_preference and seat_preference != "any" and len(preferred_pool) >= people:
            return {
                "ok": True,
                "assigned_seats": preferred_pool[:people],
                "preference_satisfied": True,
                "available_by_seat": dict(inventory),
                "reasons": [],
            }

        return {
            "ok": True,
            "assigned_seats": any_pool[:people],
            "preference_satisfied": seat_preference in (None, "any"),
            "available_by_seat": dict(inventory),
            "reasons": [],
        }

    def _apply_seat_delta(
        self,
        train_id: str,
        date: str,
        train_class: str,
        seats: List[str],
        delta: int,
    ) -> None:
        state = self._get_train_state()
        inventory = (
            state.get("seat_inventory", {})
            .get(train_id, {})
            .get(date, {})
            .get(train_class)
        )
        if inventory is None:
            raise ValueError(
                f"No seat inventory for {train_id} {date} {train_class}"
            )
        seat_counts: Dict[str, int] = {}
        for seat in seats:
            if seat not in inventory:
                raise ValueError(f"Seat {seat} not found for class {train_class}")
            seat_counts[seat] = seat_counts.get(seat, 0) + 1
        for seat, count in seat_counts.items():
            new_value = inventory[seat] + delta * count
            if new_value < 0:
                raise ValueError(
                    f"Inventory would go negative for {train_id} {date} {train_class} {seat}"
                )
        for seat, count in seat_counts.items():
            inventory[seat] += delta * count

    def _get_train_booking(self, booking_id: str) -> Dict[str, Any]:
        bookings = self._get_train_state().get("bookings", [])
        for booking in bookings:
            if booking.get("booking_id") == booking_id:
                return booking
        raise ValueError(f"Train booking {booking_id} not found")

    @is_tool(ToolType.READ)
    def train_search(
        self,
        date: str,
        departure: Optional[str] = None,
        destination: Optional[str] = None,
        train_id: Optional[str] = None,
        leave_after: Optional[str] = None,
        arrive_by: Optional[str] = None,
        train_class: Optional[str] = None,
        people: Optional[int] = None,
        seat_preference: Optional[str] = None,
        seat_requests: Optional[Dict[str, Any]] = None,
        available_only: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """
        Search trains by route/date with optional availability checks.

        Args:
            date: Travel date (YYYY-MM-DD).
            departure: Departure station (optional).
            destination: Destination station (optional).
            train_id: Specific train id to filter by.
            leave_after: Earliest departure time (HH:MM).
            arrive_by: Latest arrival time (HH:MM).
            train_class: Class filter (standard/first/business).
            people: Number of passengers.
            seat_preference: window/aisle/any or seat letter.
            seat_requests: Seat count mapping, e.g. {"A": 2, "B": 1}.
            available_only: If true, only return options with sufficient seats.

        Returns:
            A list of train records or itinerary records. When departure+destination
            are provided, returns 0/1-transfer itineraries with segment lists.

        Raises:
            ValueError: If required fields are missing or seat constraints are invalid.
        """
        train_class = self._normalize_train_class(train_class)
        seat_preference = self._normalize_seat_preference(seat_preference)
        seat_requests = self._normalize_seat_requests(seat_requests)
        self._ensure_date_in_range(date)
        weekday = self._date_to_weekday(date)
        if seat_requests and seat_preference not in (None, "any"):
            raise ValueError("seat_preference cannot be combined with seat_requests")
        if seat_preference and not train_class:
            raise ValueError("train_class is required when seat_preference is provided")
        if seat_requests and not train_class:
            raise ValueError("train_class is required when seat_requests are provided")
        if seat_requests and people is None:
            people = sum(seat_requests.values())
        if seat_requests and people is not None:
            if sum(seat_requests.values()) != int(people):
                raise ValueError("people must match total seat_requests")
        if people is not None and not train_class:
            raise ValueError("train_class is required when people is provided")
        if available_only and (train_class is None or people is None):
            raise ValueError(
                "train_class and people are required when available_only is set"
            )
        min_transfer_minutes = 10

        leave_after_minutes = (
            self._parse_train_time_minutes(leave_after) if leave_after else None
        )
        arrive_by_minutes = (
            self._parse_train_time_minutes(arrive_by) if arrive_by else None
        )

        results = []
        if train_id or not (departure and destination):
            for train in self.db.trains:
                if train_id and train.trainID != train_id:
                    continue
                if not train_id:
                    if departure and (train.departure or "").lower() != departure.lower():
                        continue
                    if destination and (train.destination or "").lower() != destination.lower():
                        continue
                if train.day != weekday:
                    continue
                if not self._time_ok(train, leave_after_minutes, arrive_by_minutes):
                    continue
                train_data = train.model_dump()

                if people is not None:
                    per_seat_price = self._parse_price(train.price)
                    train_data["price_per_seat"] = per_seat_price
                    train_data["total_price"] = round(
                        per_seat_price * int(people), 2
                    )

                if train_class is not None:
                    state = self._get_train_state()
                    class_inventory = (
                        state.get("seat_inventory", {})
                        .get(train.trainID, {})
                        .get(date, {})
                        .get(train_class)
                    )
                    if class_inventory is None:
                        continue

                if people is not None and train_class is not None:
                    assignment = self._assign_seats(
                        train_id=train.trainID,
                        date=date,
                        train_class=train_class,
                        people=int(people),
                        seat_preference=seat_preference,
                        seat_requests=seat_requests,
                    )
                    if available_only and not assignment["ok"]:
                        continue
                    train_data["availability_ok"] = assignment["ok"]
                    train_data["availability_reasons"] = assignment["reasons"]
                    train_data["assigned_seats"] = assignment["assigned_seats"]
                    train_data["preference_satisfied"] = assignment[
                        "preference_satisfied"
                    ]

                results.append(train_data)
            return results

        dep_key = departure.strip().lower()
        dest_key = destination.strip().lower()
        if dep_key == dest_key:
            raise ValueError("departure and destination must be different")

        trains = [t for t in self.db.trains if t.day == weekday]
        trains_by_departure: Dict[str, List[Train]] = {}
        for train in trains:
            key = (train.departure or "").strip().lower()
            trains_by_departure.setdefault(key, []).append(train)

        def build_segment(train: Train) -> Dict[str, Any]:
            segment = train.model_dump()
            if people is not None:
                price_per_seat = self._parse_price(train.price)
                segment["price_per_seat"] = price_per_seat
                segment["total_price"] = round(price_per_seat * int(people), 2)
            if train_class is not None:
                state = self._get_train_state()
                class_inventory = (
                    state.get("seat_inventory", {})
                    .get(train.trainID, {})
                    .get(date, {})
                    .get(train_class)
                )
                if class_inventory is None:
                    return {}
            if people is not None and train_class is not None:
                assignment = self._assign_seats(
                    train_id=train.trainID,
                    date=date,
                    train_class=train_class,
                    people=int(people),
                    seat_preference=seat_preference,
                    seat_requests=seat_requests,
                )
                segment["availability_ok"] = assignment["ok"]
                segment["availability_reasons"] = assignment["reasons"]
                segment["assigned_seats"] = assignment["assigned_seats"]
                segment["preference_satisfied"] = assignment[
                    "preference_satisfied"
                ]
            return segment

        # Direct itineraries.
        for train in trains_by_departure.get(dep_key, []):
            if (train.destination or "").strip().lower() != dest_key:
                continue
            if not self._time_ok(train, leave_after_minutes, arrive_by_minutes):
                continue
            segment = build_segment(train)
            if not segment:
                continue
            if available_only and not segment.get("availability_ok", True):
                continue
            itinerary = {
                "transfers": 0,
                "segments": [segment],
                "segment_train_ids": [train.trainID],
                "departure": train.departure,
                "destination": train.destination,
                "leaveAt": train.leaveAt,
                "arriveBy": train.arriveBy,
            }
            if people is not None:
                itinerary["total_price"] = segment.get("total_price")
            results.append(itinerary)

        # 1-transfer itineraries.
        for first in trains_by_departure.get(dep_key, []):
            mid_key = (first.destination or "").strip().lower()
            if not mid_key or mid_key == dest_key:
                continue
            if not self._time_ok(first, leave_after_minutes, None):
                continue
            first_arrive = (
                self._parse_train_time_minutes(first.arriveBy)
                if first.arriveBy
                else None
            )
            if first_arrive is None:
                continue
            for second in trains_by_departure.get(mid_key, []):
                if (second.destination or "").strip().lower() != dest_key:
                    continue
                if not self._time_ok(second, None, arrive_by_minutes):
                    continue
                if not second.leaveAt:
                    continue
                second_leave = self._parse_train_time_minutes(second.leaveAt)
                if second_leave - first_arrive < min_transfer_minutes:
                    continue
                segment_first = build_segment(first)
                if not segment_first:
                    continue
                segment_second = build_segment(second)
                if not segment_second:
                    continue
                if available_only and (
                    not segment_first.get("availability_ok", True)
                    or not segment_second.get("availability_ok", True)
                ):
                    continue
                itinerary = {
                    "transfers": 1,
                    "transfer_station": first.destination,
                    "segments": [segment_first, segment_second],
                    "segment_train_ids": [first.trainID, second.trainID],
                    "departure": first.departure,
                    "destination": second.destination,
                    "leaveAt": first.leaveAt,
                    "arriveBy": second.arriveBy,
                }
                if people is not None:
                    total_price = 0.0
                    total_price += segment_first.get("total_price", 0.0)
                    total_price += segment_second.get("total_price", 0.0)
                    itinerary["total_price"] = round(total_price, 2)
                results.append(itinerary)

        def sort_key(item: Dict[str, Any]) -> int:
            leave_time = item.get("leaveAt")
            if not leave_time:
                return 0
            return self._parse_train_time_minutes(leave_time)

        results.sort(key=lambda x: (x.get("transfers", 0), sort_key(x)))
        return results

    @is_tool(ToolType.READ)
    def train_check_seats(
        self,
        train_id: str,
        date: str,
        train_class: str,
        people: int,
        seat_preference: Optional[str] = None,
        seat_requests: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Check seat availability and propose assignments.

        Args:
            train_id: Train id.
            date: Travel date (YYYY-MM-DD).
            train_class: Class to check.
            people: Number of passengers.
            seat_preference: window/aisle/any or seat letter.
            seat_requests: Seat count mapping, e.g. {"A": 2, "B": 1}.

        Returns:
            Availability result with assigned seats and reasons if unavailable.

        Raises:
            ValueError: If inputs are invalid or constraints conflict.
        """
        train_class = self._normalize_train_class(train_class)
        seat_preference = self._normalize_seat_preference(seat_preference)
        seat_requests = self._normalize_seat_requests(seat_requests)
        if people <= 0:
            raise ValueError("people must be a positive integer")
        self._ensure_date_in_range(date)
        self._get_train(train_id)
        if seat_requests and seat_preference not in (None, "any"):
            raise ValueError("seat_preference cannot be combined with seat_requests")
        if seat_requests and sum(seat_requests.values()) != int(people):
            raise ValueError("people must match total seat_requests")

        assignment = self._assign_seats(
            train_id=train_id,
            date=date,
            train_class=train_class,
            people=int(people),
            seat_preference=seat_preference,
            seat_requests=seat_requests,
        )
        assignment.update(
            {
                "train_id": train_id,
                "date": date,
                "class": train_class,
                "people": int(people),
                "seat_preference": seat_preference,
                "seat_requests": seat_requests,
            }
        )
        return assignment

    @is_tool(ToolType.WRITE)
    def train_book(
        self,
        train_id: str,
        date: str,
        train_class: str,
        people: int,
        contact_name: str,
        contact_phone: str,
        pay_amount: float,
        seat_preference: Optional[str] = None,
        seat_requests: Optional[Dict[str, Any]] = None,
        passenger_names: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Book train seats and deduct contact balance.

        Args:
            train_id: Train id.
            date: Travel date (YYYY-MM-DD).
            train_class: Class to book.
            people: Number of passengers.
            contact_name: Contact name for payment.
            contact_phone: Contact phone for payment.
            pay_amount: Exact total price.
            seat_preference: window/aisle/any or seat letter.
            seat_requests: Seat count mapping, e.g. {"A": 2, "B": 1}.
            passenger_names: Optional passenger list.

        Returns:
            The created booking record.

        Raises:
            ValueError: If availability fails, payment does not match, or balance is insufficient.
        """
        train_class = self._normalize_train_class(train_class)
        seat_preference = self._normalize_seat_preference(seat_preference)
        seat_requests = self._normalize_seat_requests(seat_requests)
        if passenger_names and len(passenger_names) != int(people):
            raise ValueError("passenger_names length must match people")
        if seat_requests and seat_preference not in (None, "any"):
            raise ValueError("seat_preference cannot be combined with seat_requests")
        if seat_requests and sum(seat_requests.values()) != int(people):
            raise ValueError("people must match total seat_requests")

        self._ensure_date_in_range(date)
        train = self._get_train(train_id)
        assignment = self._assign_seats(
            train_id=train_id,
            date=date,
            train_class=train_class,
            people=int(people),
            seat_preference=seat_preference,
            seat_requests=seat_requests,
        )
        if not assignment["ok"]:
            raise ValueError(f"Seats not available: {assignment['reasons']}")

        price_per_ticket = self._parse_price(train.price)
        total_price = round(price_per_ticket * int(people), 2)
        if round(float(pay_amount), 2) != total_price:
            raise ValueError(
                f"pay_amount {pay_amount} does not match total_price {total_price}"
            )

        contact = self._get_contact(contact_name, contact_phone)
        if contact.balance < total_price:
            raise ValueError(
                f"Insufficient balance: {contact.balance} < {total_price}"
            )
        contact.balance -= total_price

        booking_id = self._get_new_train_booking_id()
        reference = self._get_new_train_reference(booking_id)

        self._apply_seat_delta(
            train_id=train_id,
            date=date,
            train_class=train_class,
            seats=assignment["assigned_seats"],
            delta=-1,
        )

        booking = {
            "booking_id": booking_id,
            "reference": reference,
            "train_id": train_id,
            "date": date,
            "class": train_class,
            "people": int(people),
            "contact_name": contact_name,
            "contact_phone": contact_phone,
            "seat_preference": seat_preference,
            "seat_requests": seat_requests,
            "preference_satisfied": assignment["preference_satisfied"],
            "seat_assignments": assignment["assigned_seats"],
            "passenger_names": passenger_names,
            "total_price": total_price,
            "payment_history": [
                {"payment_id": f"payment_{booking_id}_1", "amount": total_price}
            ],
            "status": "booked",
        }
        self._get_train_state()["bookings"].append(booking)
        add_contact_booking(contact, "train", booking_id, "booked")
        return booking

    @is_tool(ToolType.WRITE)
    def train_modify(
        self,
        booking_id: str,
        changes: Dict[str, Any],
        contact_name: str,
        contact_phone: str,
        pay_amount: float,
    ) -> Dict[str, Any]:
        """
        Modify a train booking.

        Args:
            booking_id: Booking id to modify.
            changes: Fields to change (train_id/date/class/people/seat_preference/seat_requests).
            contact_name: Contact name for verification and payment.
            contact_phone: Contact phone for verification and payment.
            pay_amount: Additional charge if delta > 0, otherwise 0.

        Returns:
            The updated booking record.

        Raises:
            ValueError: If booking is not active, contact does not match, availability
                fails, or payment rules are violated.
        """
        booking = self._get_train_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        self._ensure_booking_contact(booking, contact_name, contact_phone)

        current_train_id = booking["train_id"]
        current_date = booking["date"]
        current_class = booking["class"]
        current_seats = booking["seat_assignments"]

        released = False
        new_applied = False
        assignment: Optional[Dict[str, Any]] = None
        new_train_id = current_train_id
        new_date = current_date
        new_class = current_class
        try:
            self._apply_seat_delta(
                current_train_id, current_date, current_class, current_seats, delta=1
            )
            released = True

            if "contact_name" in changes or "contact_phone" in changes:
                proposed_name = changes.get("contact_name", contact_name)
                proposed_phone = changes.get("contact_phone", contact_phone)
                if contact_key(proposed_name, proposed_phone) != contact_key(
                    contact_name, contact_phone
                ):
                    raise ValueError("Contact change is not allowed")

            new_train_id = changes.get("train_id", current_train_id)
            new_date = changes.get("date", current_date)
            new_class = self._normalize_train_class(
                changes.get("class", current_class)
            )
            new_people = int(changes.get("people", booking["people"]))
            new_preference = self._normalize_seat_preference(
                changes.get("seat_preference", booking.get("seat_preference"))
            )
            new_requests = self._normalize_seat_requests(
                changes.get("seat_requests", booking.get("seat_requests"))
            )
            if new_requests and new_preference not in (None, "any"):
                raise ValueError("seat_preference cannot be combined with seat_requests")
            if new_requests and sum(new_requests.values()) != new_people:
                raise ValueError("people must match total seat_requests")
            new_passengers = changes.get(
                "passenger_names", booking.get("passenger_names")
            )
            if new_passengers and len(new_passengers) != new_people:
                raise ValueError("passenger_names length must match people")

            self._ensure_date_in_range(new_date)
            train = self._get_train(new_train_id)
            assignment = self._assign_seats(
                train_id=new_train_id,
                date=new_date,
                train_class=new_class,
                people=new_people,
                seat_preference=new_preference,
                seat_requests=new_requests,
            )
            if not assignment["ok"]:
                raise ValueError(f"Seats not available: {assignment['reasons']}")

            new_total = round(self._parse_price(train.price) * new_people, 2)
            old_total = float(booking["total_price"])
            delta = round(new_total - old_total, 2)

            if round(float(pay_amount), 2) != delta:
                raise ValueError(
                    f"pay_amount {pay_amount} does not match price delta {delta}"
                )

            contact = self._get_contact(contact_name, contact_phone)
            if delta > 0 and contact.balance < delta:
                raise ValueError(f"Insufficient balance: {contact.balance} < {delta}")

            self._apply_seat_delta(
                new_train_id,
                new_date,
                new_class,
                assignment["assigned_seats"],
                delta=-1,
            )
            new_applied = True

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
                    "train_id": new_train_id,
                    "date": new_date,
                    "class": new_class,
                    "people": new_people,
                    "seat_preference": new_preference,
                    "seat_requests": new_requests,
                    "preference_satisfied": assignment["preference_satisfied"],
                    "seat_assignments": assignment["assigned_seats"],
                    "passenger_names": new_passengers,
                    "total_price": new_total,
                }
            )
            return booking
        except Exception:
            if new_applied and assignment is not None:
                self._apply_seat_delta(
                    new_train_id,
                    new_date,
                    new_class,
                    assignment["assigned_seats"],
                    delta=1,
                )
            if released:
                self._apply_seat_delta(
                    current_train_id,
                    current_date,
                    current_class,
                    current_seats,
                    delta=-1,
                )
            raise

    @is_tool(ToolType.WRITE)
    def train_cancel(
        self, booking_id: str, contact_name: str, contact_phone: str
    ) -> Dict[str, Any]:
        """
        Cancel a train booking and refund balance.

        Args:
            booking_id: Booking id to cancel.
            contact_name: Contact name for verification.
            contact_phone: Contact phone for verification.

        Returns:
            The cancelled booking record.

        Raises:
            ValueError: If booking is not active or contact does not match.
        """
        booking = self._get_train_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        self._ensure_booking_contact(booking, contact_name, contact_phone)

        self._apply_seat_delta(
            booking["train_id"],
            booking["date"],
            booking["class"],
            booking["seat_assignments"],
            delta=1,
        )

        contact = self._get_contact(contact_name, contact_phone)
        refund_amount = float(booking["total_price"])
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
    def train_get_booking(
        self,
        booking_id: Optional[str] = None,
        contact_name: Optional[str] = None,
        contact_phone: Optional[str] = None,
    ) -> Any:
        """
        Get train booking(s) by id or contact.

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
            return self._get_train_booking(booking_id)
        if not contact_name or not contact_phone:
            raise ValueError("booking_id or contact_name+contact_phone is required")
        target_key = contact_key(contact_name, contact_phone)
        return [
            booking
            for booking in self._get_train_state().get("bookings", [])
            if contact_key(
                booking.get("contact_name", ""), booking.get("contact_phone", "")
            )
            == target_key
        ]
