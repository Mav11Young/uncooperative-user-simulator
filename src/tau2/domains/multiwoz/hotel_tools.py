from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import Contact, Hotel, MultiWOZDB
from tau2.domains.multiwoz.utils import (
    contact_key,
    add_contact_booking,
    set_contact_booking_status,
)


class HotelTools(ToolKitBase):
    """Hotel tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _get_contact(self, contact_name: str, contact_phone: str) -> Contact:
        if not contact_name or not contact_phone:
            raise ValueError("contact_name and contact_phone are required for payment")
        key = contact_key(contact_name, contact_phone)
        if key not in self.db.contacts:
            raise ValueError(f"Contact {contact_name} {contact_phone} not found")
        return self.db.contacts[key]

    def _ensure_contact_matches_guest(
        self, guest_info: Optional[Dict[str, Any]], contact_name: str, contact_phone: str
    ) -> None:
        if not guest_info:
            raise ValueError("guest_info missing from booking")
        guest_key = contact_key(
            guest_info.get("contact_name", ""), guest_info.get("contact_phone", "")
        )
        provided_key = contact_key(contact_name, contact_phone)
        if guest_key != provided_key:
            raise ValueError("Contact does not match booking guest_info")

    def _get_hotel_state(self) -> Dict[str, Any]:
        if not self.db.hotel_state:
            raise ValueError("Hotel state not loaded")
        if "bookings" not in self.db.hotel_state:
            self.db.hotel_state["bookings"] = []
        return self.db.hotel_state

    def _resolve_hotel_id(self, hotel_id_or_name: str) -> str:
        def normalize_name(value: str) -> str:
            normalized = str(value).strip().lower()
            if normalized.startswith("the "):
                normalized = normalized[4:]
            return normalized

        for hotel in self.db.hotels:
            if str(hotel.id).lower() == str(hotel_id_or_name).lower():
                return str(hotel.id)
        matches = [
            hotel
            for hotel in self.db.hotels
            if normalize_name(hotel.name or "") == normalize_name(hotel_id_or_name)
        ]
        if len(matches) == 1:
            return str(matches[0].id)
        if len(matches) > 1:
            raise ValueError(f"Hotel name '{hotel_id_or_name}' is not unique")
        raise ValueError(f"Hotel {hotel_id_or_name} not found")

    def _get_hotel(self, hotel_id: str) -> Hotel:
        resolved_id = self._resolve_hotel_id(hotel_id)
        for hotel in self.db.hotels:
            if str(hotel.id) == resolved_id:
                return hotel
        raise ValueError(f"Hotel {hotel_id} not found")

    def _normalize_room_request(self, room_request: Any) -> List[Dict[str, Any]]:
        if room_request is None:
            raise ValueError("room_request is required")
        normalized: List[Dict[str, Any]] = []
        if isinstance(room_request, dict):
            if "room_type" in room_request or "type" in room_request:
                room_type = room_request.get("room_type") or room_request.get("type")
                count = (
                    room_request.get("count")
                    or room_request.get("rooms")
                    or room_request.get("number_of_rooms")
                    or room_request.get("num_rooms")
                )
                if room_type is None or count is None:
                    raise ValueError("room_request needs room_type and count")
                normalized.append(
                    {"room_type": str(room_type), "count": int(count)}
                )
            else:
                for room_type, count in room_request.items():
                    normalized.append(
                        {"room_type": str(room_type), "count": int(count)}
                    )
        elif isinstance(room_request, list):
            for item in room_request:
                if not isinstance(item, dict):
                    raise ValueError("room_request list items must be objects")
                room_type = item.get("room_type") or item.get("type")
                count = (
                    item.get("count")
                    or item.get("rooms")
                    or item.get("number_of_rooms")
                    or item.get("num_rooms")
                )
                if room_type is None or count is None:
                    raise ValueError("room_request items need room_type and count")
                normalized.append(
                    {"room_type": str(room_type), "count": int(count)}
                )
        else:
            raise ValueError("room_request must be a map or list of objects")
        if not normalized:
            raise ValueError("room_request cannot be empty")
        combined: Dict[str, int] = {}
        order: List[str] = []
        for item in normalized:
            count = int(item["count"])
            if count <= 0:
                raise ValueError("room_request count must be positive")
            room_type = str(item["room_type"])
            if room_type in combined:
                combined[room_type] += count
            else:
                combined[room_type] = count
                order.append(room_type)
        return [{"room_type": room_type, "count": combined[room_type]} for room_type in order]

    def _get_total_capacity(
        self,
        room_types: Dict[str, Any],
        room_request: List[Dict[str, Any]],
    ) -> Optional[int]:
        total_capacity = 0
        for item in room_request:
            room_type = item["room_type"]
            capacity = room_types.get(room_type, {}).get("capacity")
            if capacity is None:
                return None
            total_capacity += int(capacity) * int(item["count"])
        return total_capacity

    def _get_stay_dates(self, check_in_date: str, nights: int) -> List[str]:
        if nights <= 0:
            raise ValueError("nights must be a positive integer")
        try:
            start = datetime.strptime(check_in_date, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("check_in_date must be YYYY-MM-DD") from exc
        return [
            (start + timedelta(days=offset)).strftime("%Y-%m-%d")
            for offset in range(nights)
        ]

    def _ensure_dates_in_range(self, dates: List[str]) -> None:
        hotel_state = self._get_hotel_state()
        date_range = hotel_state.get("date_range", {})
        start = date_range.get("start_date")
        end = date_range.get("end_date")
        if not start or not end:
            raise ValueError("Hotel state date_range is missing")
        if dates[0] < start or dates[-1] > end:
            raise ValueError(
                f"Date range {dates[0]}..{dates[-1]} outside state range {start}..{end}"
            )

    def _require_guest_info(self, guest_info: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(guest_info, dict):
            raise ValueError("guest_info is required and must be an object")
        contact_name = guest_info.get("contact_name")
        contact_phone = guest_info.get("contact_phone")
        if not contact_name:
            raise ValueError("guest_info.contact_name is required")
        if not contact_phone:
            raise ValueError("guest_info.contact_phone is required")
        return {"contact_name": contact_name, "contact_phone": contact_phone}

    def _get_new_hotel_booking_id(self) -> str:
        bookings = self._get_hotel_state().get("bookings", [])
        existing = {b.get("booking_id") for b in bookings}
        index = 1
        while True:
            booking_id = f"hotel_booking_{index}"
            if booking_id not in existing:
                return booking_id
            index += 1

    def _get_new_hotel_reference(self, booking_id: str) -> str:
        suffix = booking_id.split("_")[-1].zfill(3)
        return f"REF_HOTEL_{suffix}"

    def _apply_inventory_delta(
        self,
        hotel_id: str,
        dates: List[str],
        room_request: List[Dict[str, Any]],
        delta: int,
    ) -> None:
        hotel_state = self._get_hotel_state()
        inventory = hotel_state.get("inventory", {}).get(hotel_id)
        if inventory is None:
            raise ValueError(f"No inventory found for hotel {hotel_id}")
        adjustments = []
        for date in dates:
            if date not in inventory:
                raise ValueError(f"Date {date} not found in inventory for {hotel_id}")
            for item in room_request:
                room_type = item["room_type"]
                count = item["count"]
                if room_type not in inventory[date]:
                    raise ValueError(
                        f"Room type {room_type} not found in inventory for {hotel_id}"
                    )
                new_value = inventory[date][room_type] + delta * count
                if new_value < 0:
                    raise ValueError(
                        f"Inventory would go negative for {hotel_id} {room_type} on {date}"
                    )
                adjustments.append((date, room_type, new_value))
        for date, room_type, new_value in adjustments:
            inventory[date][room_type] = new_value

    def _get_hotel_booking(self, booking_id: str) -> Dict[str, Any]:
        bookings = self._get_hotel_state().get("bookings", [])
        for booking in bookings:
            if booking.get("booking_id") == booking_id:
                return booking
        raise ValueError(f"Hotel booking {booking_id} not found")

    def _check_availability_and_price(
        self,
        hotel_id: str,
        check_in_date: str,
        nights: int,
        room_request: Any,
        people: Optional[int] = None,
    ) -> Dict[str, Any]:
        resolved_id = self._resolve_hotel_id(hotel_id)
        hotel_state = self._get_hotel_state()
        inventory = hotel_state.get("inventory", {}).get(resolved_id)
        if inventory is None:
            raise ValueError(f"No inventory found for hotel {resolved_id}")
        room_types = hotel_state.get("room_types", {}).get(resolved_id)
        if room_types is None:
            raise ValueError(f"No room types found for hotel {resolved_id}")
        daily_prices = hotel_state.get("daily_prices", {}).get(resolved_id)
        if daily_prices is None:
            raise ValueError(f"No daily prices found for hotel {resolved_id}")

        normalized_request = self._normalize_room_request(room_request)
        dates = self._get_stay_dates(check_in_date, nights)
        self._ensure_dates_in_range(dates)

        shortfalls = []
        availability = {}
        nightly_prices = {}
        total_price = 0
        people_value = None
        total_capacity = None

        if people is not None:
            try:
                people_value = int(people)
            except (TypeError, ValueError) as exc:
                raise ValueError("people must be a positive integer") from exc
            if people_value <= 0:
                raise ValueError("people must be a positive integer")
            total_capacity = self._get_total_capacity(room_types, normalized_request)
            if total_capacity is not None and people_value > total_capacity:
                shortfalls.append(
                    {
                        "date": dates[0],
                        "room_type": "capacity",
                        "requested": people_value,
                        "available": total_capacity,
                        "reason": "insufficient_capacity",
                    }
                )

        for date in dates:
            availability[date] = {}
            nightly_prices[date] = {}
            date_inventory = inventory.get(date, {})
            date_prices = daily_prices.get(date, {})
            for item in normalized_request:
                room_type = item["room_type"]
                count = item["count"]
                if room_type not in room_types:
                    shortfalls.append(
                        {
                            "date": date,
                            "room_type": room_type,
                            "requested": count,
                            "available": 0,
                            "reason": "room_type_not_offered",
                        }
                    )
                    continue
                available = int(date_inventory.get(room_type, 0))
                availability[date][room_type] = available
                if available < count:
                    shortfalls.append(
                        {
                            "date": date,
                            "room_type": room_type,
                            "requested": count,
                            "available": available,
                            "reason": "insufficient_inventory",
                        }
                    )
                price = date_prices.get(room_type)
                if price is None:
                    raise ValueError(
                        f"Price missing for {resolved_id} {room_type} on {date}"
                    )
                nightly_prices[date][room_type] = price
                total_price += int(price) * count

        return {
            "ok": len(shortfalls) == 0,
            "hotel_id": resolved_id,
            "check_in_date": check_in_date,
            "nights": nights,
            "dates": dates,
            "room_request": normalized_request,
            "availability": availability,
            "shortfalls": shortfalls,
            "nightly_prices": nightly_prices,
            "total_price": total_price,
            "people": people_value,
            "capacity": total_capacity,
        }

    @is_tool(ToolType.READ)
    def hotel_search(
        self,
        hotel_id: Optional[str] = None,
        name: Optional[str] = None,
        area: Optional[str] = None,
        internet: Optional[str] = None,
        parking: Optional[str] = None,
        pricerange: Optional[str] = None,
        stars: Optional[str] = None,
        type: Optional[str] = None,
        breakfast_included: Optional[str] = None,
        checkout_time: Optional[str] = None,
        checkout_time_min: Optional[str] = None,
        checkout_time_max: Optional[str] = None,
        room_type: Optional[str] = None,
        date: Optional[str] = None,
        nights: Optional[int] = None,
        room_request: Any = None,
        people: Optional[int] = None,
        max_total_price: Optional[float] = None,
        available_only: Optional[bool] = None,
        sort_by: Optional[str] = None,
        sort_order: Optional[str] = "asc",
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Search hotels by static filters with optional availability/price checks.

        Args:
            hotel_id: Filter by hotel id.
            name: Filter by hotel name (case-insensitive).
            area: Filter by area (e.g., north, centre).
            internet: Filter by internet availability.
            parking: Filter by parking availability.
            pricerange: Filter by price range (cheap/moderate/expensive).
            stars: Filter by star rating.
            type: Filter by hotel type (hotel/guesthouse/etc).
            breakfast_included: Filter by breakfast inclusion.
            checkout_time: Filter by checkout time (HH:MM).
            checkout_time_min: Filter by checkout time >= HH:MM.
            checkout_time_max: Filter by checkout time <= HH:MM.
            room_type: Filter by available room type.
            date: Check-in date (YYYY-MM-DD) for availability checks.
            nights: Number of nights for availability checks.
            room_request: Room request map/list for availability checks.
            people: Total number of guests for capacity checks.
            max_total_price: Maximum total price filter (requires availability check).
            available_only: If true, only return available hotels (requires availability).
            sort_by: Sorting key; supported values: total_price, stars.
            sort_order: Sorting order; asc or desc.
            limit: Optional cap on number of results (applied after sorting).

        Returns:
            A list of hotel records. When availability checks are requested, each
            result includes availability_ok, availability_shortfalls, total_price.

        Raises:
            ValueError: If required availability fields are missing or sort options
                are invalid.
        """
        hotel_state = self._get_hotel_state()
        use_availability = any(
            value is not None
            for value in [date, nights, room_request, max_total_price, available_only]
        )
        if use_availability and (date is None or nights is None or room_request is None):
            raise ValueError(
                "date, nights, and room_request are required for availability filtering"
            )
        sort_by_value = sort_by.lower() if sort_by else None
        sort_order_value = sort_order.lower() if sort_order else "asc"
        if sort_by_value and sort_by_value not in {"total_price", "stars"}:
            raise ValueError("sort_by must be total_price or stars")
        if sort_by_value and sort_order_value not in {"asc", "desc"}:
            raise ValueError("sort_order must be asc or desc")
        if sort_by_value and not use_availability:
            raise ValueError("sort_by requires date, nights, and room_request")
        if limit is not None:
            try:
                limit_value = int(limit)
            except (TypeError, ValueError) as exc:
                raise ValueError("limit must be a positive integer") from exc
            if limit_value <= 0:
                raise ValueError("limit must be a positive integer")
        else:
            limit_value = None
        results = []
        def normalize_name(value: Optional[str]) -> str:
            if not value:
                return ""
            normalized = value.strip().lower()
            if normalized.startswith("the "):
                normalized = normalized[4:]
            return normalized

        def parse_time(value: str) -> int:
            parts = value.split(":")
            if len(parts) != 2:
                raise ValueError("checkout_time must be HH:MM")
            try:
                hours = int(parts[0])
                minutes = int(parts[1])
            except ValueError as exc:
                raise ValueError("checkout_time must be HH:MM") from exc
            if not (0 <= hours <= 23 and 0 <= minutes <= 59):
                raise ValueError("checkout_time must be HH:MM")
            return hours * 60 + minutes

        checkout_time_value = None
        checkout_time_min_value = None
        checkout_time_max_value = None
        if checkout_time:
            checkout_time_value = parse_time(checkout_time)
        if checkout_time_min:
            checkout_time_min_value = parse_time(checkout_time_min)
        if checkout_time_max:
            checkout_time_max_value = parse_time(checkout_time_max)

        for hotel in self.db.hotels:
            if hotel_id and str(hotel.id).lower() != str(hotel_id).lower():
                continue
            if name and normalize_name(hotel.name) != normalize_name(name):
                continue
            if area and (hotel.area or "").lower() != area.lower():
                continue
            if internet and (hotel.internet or "").lower() != internet.lower():
                continue
            if parking and (hotel.parking or "").lower() != parking.lower():
                continue
            if pricerange and (hotel.pricerange or "").lower() != pricerange.lower():
                continue
            if stars and str(hotel.stars).lower() != str(stars).lower():
                continue
            if type and (hotel.type or "").lower() != type.lower():
                continue
            if breakfast_included and (
                getattr(hotel, "breakfast_included", None) or ""
            ).lower() != breakfast_included.lower():
                continue
            if (
                checkout_time_value is not None
                or checkout_time_min_value is not None
                or checkout_time_max_value is not None
            ):
                raw_time = getattr(hotel, "checkout_time", None)
                if not raw_time:
                    continue
                try:
                    hotel_checkout_time = parse_time(str(raw_time))
                except ValueError:
                    continue
                if checkout_time_value is not None and hotel_checkout_time != checkout_time_value:
                    continue
                if checkout_time_min_value is not None and hotel_checkout_time < checkout_time_min_value:
                    continue
                if checkout_time_max_value is not None and hotel_checkout_time > checkout_time_max_value:
                    continue

            room_types = hotel_state.get("room_types", {}).get(str(hotel.id), {})
            if room_type and room_type not in room_types:
                continue

            hotel_data = hotel.model_dump()
            if use_availability:
                availability = self._check_availability_and_price(
                    hotel_id=str(hotel.id),
                    check_in_date=date,
                    nights=int(nights),
                    room_request=room_request,
                    people=people,
                )
                if available_only and not availability["ok"]:
                    continue
                if sort_by_value and not availability["ok"]:
                    continue
                if max_total_price is not None and availability["total_price"] > float(
                    max_total_price
                ):
                    continue
                hotel_data["availability_ok"] = availability["ok"]
                hotel_data["availability_shortfalls"] = availability["shortfalls"]
                hotel_data["total_price"] = availability["total_price"]
            results.append(hotel_data)
        if sort_by_value == "total_price":
            def sort_key(item: Dict[str, Any]) -> tuple:
                available = item.get("availability_ok", True)
                price = item.get("total_price")
                if price is None:
                    price_value = float("inf") if sort_order_value == "asc" else float("-inf")
                else:
                    price_value = float(price)
                if sort_order_value == "asc":
                    return (not available, price_value, item.get("id", ""))
                return (not available, -price_value, item.get("id", ""))

            results.sort(key=sort_key)
        if sort_by_value == "stars":
            def parse_stars(value: Any) -> float:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return -1.0

            if sort_order_value == "asc":
                results.sort(
                    key=lambda item: (parse_stars(item.get("stars")), item.get("id", ""))
                )
            else:
                results.sort(
                    key=lambda item: (-parse_stars(item.get("stars")), item.get("id", ""))
                )
        if limit_value is not None:
            results = results[:limit_value]
        return results

    @is_tool(ToolType.READ)
    def hotel_check_availability_and_price(
        self,
        hotel_id: str,
        check_in_date: str,
        nights: int,
        room_request: Any,
        people: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Check availability and compute total price for a hotel stay.

        Args:
            hotel_id: Hotel id or unique name.
            check_in_date: Check-in date in YYYY-MM-DD.
            nights: Number of nights.
            room_request: Room request map or list of {room_type,count}.
            people: Total number of guests for capacity checks.

        Returns:
            Availability result including nightly prices, total_price, and
            shortfalls (if any).

        Raises:
            ValueError: If the hotel/date/room request is invalid or missing.
        """
        return self._check_availability_and_price(
            hotel_id=hotel_id,
            check_in_date=check_in_date,
            nights=nights,
            room_request=room_request,
            people=people,
        )

    @is_tool(ToolType.WRITE)
    def hotel_book(
        self,
        hotel_id: str,
        check_in_date: str,
        nights: int,
        room_request: Any,
        guest_info: Optional[Dict[str, Any]],
        people: int,
        pay_amount: int,
    ) -> Dict[str, Any]:
        """
        Book a hotel stay and deduct contact balance.

        Args:
            hotel_id: Hotel id or unique name.
            check_in_date: Check-in date in YYYY-MM-DD.
            nights: Number of nights.
            room_request: Room request map or list of {room_type,count}.
            guest_info: Booking contact info {contact_name, contact_phone}.
            people: Total number of guests staying in the booking.
            pay_amount: Exact total price.

        Returns:
            The created booking record.

        Raises:
            ValueError: If guest_info is missing, availability fails, payment does
                not match, or balance is insufficient.
        """
        guest_info = self._require_guest_info(guest_info)
        contact = self._get_contact(
            guest_info["contact_name"], guest_info["contact_phone"]
        )
        availability = self._check_availability_and_price(
            hotel_id=hotel_id,
            check_in_date=check_in_date,
            nights=nights,
            room_request=room_request,
            people=people,
        )
        if not availability["ok"]:
            raise ValueError(f"Hotel not available: {availability['shortfalls']}")
        total_price = availability["total_price"]
        if pay_amount != total_price:
            raise ValueError(
                f"pay_amount {pay_amount} does not match total_price {total_price}"
            )

        if contact.balance < pay_amount:
            raise ValueError(
                f"Insufficient balance: {contact.balance} < {pay_amount}"
            )
        contact.balance -= pay_amount

        booking_id = self._get_new_hotel_booking_id()
        reference = self._get_new_hotel_reference(booking_id)
        payment_entry = {
            "payment_id": f"payment_{booking_id}_1",
            "amount": pay_amount,
        }

        self._apply_inventory_delta(
            availability["hotel_id"],
            availability["dates"],
            availability["room_request"],
            delta=-1,
        )

        booking = {
            "booking_id": booking_id,
            "reference": reference,
            "hotel_id": availability["hotel_id"],
            "check_in_date": check_in_date,
            "nights": nights,
            "room_request": availability["room_request"],
            "people": availability["people"],
            "total_price": total_price,
            "payment_history": [payment_entry],
            "status": "booked",
            "guest_info": guest_info,
        }
        self._get_hotel_state()["bookings"].append(booking)
        add_contact_booking(contact, "hotel", booking_id, "booked")
        return booking

    @is_tool(ToolType.WRITE)
    def hotel_modify(
        self,
        booking_id: str,
        changes: Dict[str, Any],
        contact_name: str,
        contact_phone: str,
        pay_amount: int,
    ) -> Dict[str, Any]:
        """
        Modify an existing hotel booking.

        Args:
            booking_id: Booking id to modify.
            changes: Fields to change (check_in_date, nights, room_request, guest_info).
            contact_name: Contact name for verification and payment.
            contact_phone: Contact phone for verification and payment.
            pay_amount: Additional charge if delta > 0, otherwise 0.

        Returns:
            The updated booking record.

        Raises:
            ValueError: If booking is not active, contact does not match, availability
                fails, or payment rules are violated.
        """
        booking = self._get_hotel_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        self._ensure_contact_matches_guest(
            booking.get("guest_info"), contact_name, contact_phone
        )
        contact = self._get_contact(contact_name, contact_phone)

        hotel_id = booking["hotel_id"]
        current_dates = self._get_stay_dates(
            booking["check_in_date"], int(booking["nights"])
        )
        current_request = self._normalize_room_request(booking["room_request"])

        released = False
        new_applied = False
        try:
            self._apply_inventory_delta(
                hotel_id,
                current_dates,
                current_request,
                delta=1,
            )
            released = True

            new_check_in_date = changes.get(
                "check_in_date", booking["check_in_date"]
            )
            new_nights = int(changes.get("nights", booking["nights"]))
            new_room_request = changes.get("room_request", booking["room_request"])
            new_people = changes.get("people", booking.get("people"))
            new_guest_info = changes.get("guest_info")
            if new_guest_info is not None:
                new_guest_info = self._require_guest_info(new_guest_info)
                self._ensure_contact_matches_guest(
                    new_guest_info, contact_name, contact_phone
                )
            else:
                new_guest_info = booking.get("guest_info")

            availability = self._check_availability_and_price(
                hotel_id=hotel_id,
                check_in_date=new_check_in_date,
                nights=new_nights,
                room_request=new_room_request,
                people=new_people,
            )
            if not availability["ok"]:
                raise ValueError(f"Hotel not available: {availability['shortfalls']}")

            new_total = availability["total_price"]
            old_total = booking["total_price"]
            delta = new_total - old_total

            if delta > 0 and pay_amount != delta:
                raise ValueError(
                    f"pay_amount {pay_amount} does not match price delta {delta}"
                )
            if delta <= 0 and pay_amount != 0:
                raise ValueError(
                    "pay_amount must be 0 when no additional charge is required"
                )

            if delta > 0 and contact.balance < delta:
                raise ValueError(
                    f"Insufficient balance: {contact.balance} < {delta}"
                )

            self._apply_inventory_delta(
                availability["hotel_id"],
                availability["dates"],
                availability["room_request"],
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
                    "check_in_date": new_check_in_date,
                    "nights": new_nights,
                    "room_request": availability["room_request"],
                    "people": availability["people"],
                    "total_price": new_total,
                    "guest_info": new_guest_info,
                }
            )
            return booking
        except Exception:
            if new_applied:
                self._apply_inventory_delta(
                    availability["hotel_id"],
                    availability["dates"],
                    availability["room_request"],
                    delta=1,
                )
            if released:
                self._apply_inventory_delta(
                    hotel_id,
                    current_dates,
                    current_request,
                    delta=-1,
                )
            raise

    @is_tool(ToolType.WRITE)
    def hotel_cancel(
        self, booking_id: str, contact_name: str, contact_phone: str
    ) -> Dict[str, Any]:
        """
        Cancel a hotel booking and refund full amount.

        Args:
            booking_id: Booking id to cancel.
            contact_name: Contact name for verification.
            contact_phone: Contact phone for verification.

        Returns:
            The cancelled booking record.

        Raises:
            ValueError: If booking is not active or contact does not match.
        """
        booking = self._get_hotel_booking(booking_id)
        if booking.get("status") != "booked":
            raise ValueError(f"Booking {booking_id} is not active")
        self._ensure_contact_matches_guest(
            booking.get("guest_info"), contact_name, contact_phone
        )

        hotel_id = booking["hotel_id"]
        dates = self._get_stay_dates(booking["check_in_date"], int(booking["nights"]))
        room_request = self._normalize_room_request(booking["room_request"])
        self._apply_inventory_delta(hotel_id, dates, room_request, delta=1)

        contact = self._get_contact(contact_name, contact_phone)
        refund_amount = int(booking["total_price"])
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
    def hotel_get_booking(
        self,
        booking_id: Optional[str] = None,
        contact_name: Optional[str] = None,
        contact_phone: Optional[str] = None,
    ) -> Any:
        """
        Get hotel booking(s) by id or contact.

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
            return self._get_hotel_booking(booking_id)
        if not contact_name or not contact_phone:
            raise ValueError("booking_id or contact_name+contact_phone is required")
        target_key = contact_key(contact_name, contact_phone)
        matches = []
        for booking in self._get_hotel_state().get("bookings", []):
            guest_info = booking.get("guest_info") or {}
            guest_key = contact_key(
                guest_info.get("contact_name", ""), guest_info.get("contact_phone", "")
            )
            if guest_key == target_key:
                matches.append(booking)
        return matches

    @is_tool(ToolType.READ)
    def hotel_list_bookings(
        self, contact_name: str, contact_phone: str
    ) -> List[Dict[str, Any]]:
        """
        List hotel bookings for a contact.

        Args:
            contact_name: Contact name for lookup.
            contact_phone: Contact phone for lookup.

        Returns:
            A list of bookings for the contact (possibly empty).
        """
        booking_ids: set = set()
        try:
            contact = self._get_contact(contact_name, contact_phone)
            for entry in contact.bookings:
                if isinstance(entry, dict):
                    booking_id = entry.get("booking_id")
                else:
                    booking_id = entry
                if booking_id:
                    booking_ids.add(str(booking_id))
        except ValueError:
            contact = None
        target_key = contact_key(contact_name, contact_phone)
        bookings = []
        for booking in self._get_hotel_state().get("bookings", []):
            guest_info = booking.get("guest_info") or {}
            guest_key = contact_key(
                guest_info.get("contact_name", ""), guest_info.get("contact_phone", "")
            )
            if booking.get("booking_id") in booking_ids or guest_key == target_key:
                bookings.append(booking)
        return bookings

    @is_tool(ToolType.GENERIC)
    def calculate(self, expression: str) -> str:
        """
        Calculate the result of a mathematical expression.

        Args:
            expression: A simple arithmetic expression.

        Returns:
            The computed result as a string.

        Raises:
            ValueError: If the expression contains invalid characters.
        """
        if not all(char in "0123456789+-*/(). " for char in expression):
            raise ValueError("Invalid characters in expression")
        return str(round(float(eval(expression, {"__builtins__": None}, {})), 2))
