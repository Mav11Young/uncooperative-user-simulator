import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import Contact, MultiWOZDB, Train
from tau2.domains.multiwoz.utils import contact_key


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

    def _parse_time_minutes(self, time_str: str) -> int:
        try:
            parsed = datetime.strptime(time_str, "%H:%M")
        except ValueError as exc:
            raise ValueError("time must be HH:MM") from exc
        return parsed.hour * 60 + parsed.minute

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
        max_price: Optional[float] = None,
        available_only: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """Search trains by route and date with optional availability checks."""
        train_class = self._normalize_train_class(train_class)
        seat_preference = self._normalize_seat_preference(seat_preference)
        self._ensure_date_in_range(date)
        weekday = self._date_to_weekday(date)
        if seat_preference and not train_class:
            raise ValueError("train_class is required when seat_preference is provided")
        if people is not None and not train_class:
            raise ValueError("train_class is required when people is provided")
        if available_only and (train_class is None or people is None):
            raise ValueError(
                "train_class and people are required when available_only is set"
            )

        results = []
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
            if leave_after and train.leaveAt and train.leaveAt < leave_after:
                continue
            if arrive_by and train.arriveBy and train.arriveBy > arrive_by:
                continue
            train_data = train.model_dump()

            if max_price is not None:
                per_seat_price = self._parse_price(train.price)
                total_price = (
                    per_seat_price * int(people)
                    if people is not None
                    else per_seat_price
                )
                if total_price > float(max_price):
                    continue
                train_data["price_per_seat"] = per_seat_price
                if people is not None:
                    train_data["total_price"] = total_price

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

    @is_tool(ToolType.READ)
    def train_check_seats(
        self,
        train_id: str,
        date: str,
        train_class: str,
        people: int,
        seat_preference: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Check seat availability and propose assignments."""
        train_class = self._normalize_train_class(train_class)
        seat_preference = self._normalize_seat_preference(seat_preference)
        if people <= 0:
            raise ValueError("people must be a positive integer")
        self._ensure_date_in_range(date)
        self._get_train(train_id)

        assignment = self._assign_seats(
            train_id=train_id,
            date=date,
            train_class=train_class,
            people=int(people),
            seat_preference=seat_preference,
        )
        assignment.update(
            {
                "train_id": train_id,
                "date": date,
                "class": train_class,
                "people": int(people),
                "seat_preference": seat_preference,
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
        passenger_names: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Book train seats and deduct contact balance."""
        train_class = self._normalize_train_class(train_class)
        seat_preference = self._normalize_seat_preference(seat_preference)
        if passenger_names and len(passenger_names) != int(people):
            raise ValueError("passenger_names length must match people")

        self._ensure_date_in_range(date)
        train = self._get_train(train_id)
        assignment = self._assign_seats(
            train_id=train_id,
            date=date,
            train_class=train_class,
            people=int(people),
            seat_preference=seat_preference,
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
        if booking_id not in contact.bookings:
            contact.bookings.append(booking_id)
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
        """Modify a train booking."""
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
        """Cancel a train booking and refund balance."""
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
        """Get train booking(s) by id or contact."""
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
