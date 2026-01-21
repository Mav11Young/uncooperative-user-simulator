# MultiWOZ Data Schema (Source of Truth)

This file records the canonical field formats for each DB and state file.
When any field is added/changed/removed, update this file.

## Static DB Schemas

### hotel_db.json
Field | Type | Notes
---|---|---
id | string | Must be globally unique, recommended format: hotel_<num>
name | string |
address | string |
area | string | centre/east/north/south/west
internet | string | yes/no
parking | string | yes/no
phone | string |
postcode | string | lowercase, no spaces (e.g., cb21ab)
pricerange | string | cheap/moderate/expensive
stars | string/int |
takesbookings | string | yes/no
type | string | hotel/guesthouse
location | list[float] | [lat, lon]
breakfast_included | string | yes/no
checkout_time | string | HH:MM 24h

### restaurant_db.json
Field | Type | Notes
---|---|---
id | string | Must be globally unique, recommended format: rest_<num>
name | string |
address | string |
area | string |
food | string |
phone | string |
postcode | string | lowercase, no spaces (e.g., cb21ab)
pricerange | string |
type | string |
introduction | string |
signature | string |
location | list[float] | [lat, lon]
table_types | list | table capacities, e.g. [2,4,6,10]
accepts_reservations | string | yes/no
open_hours | object | opening hours by day type, e.g. {weekday:[{start,end}], weekend:[{start,end}], ...}

### attraction_db.json
Field | Type | Notes
---|---|---
id | string | Must be globally unique, recommended format: attraction_<num>
name | string |
address | string |
area | string |
phone | string |
postcode | string | lowercase, no spaces (e.g., cb21ab)
type | string |
location | list[float] | [lat, lon]
openhours | string |
entrance_fee | string | Normalized from "entrance fee"
pricerange | string | Present in data; unused today
accepts_reservations | string | yes/no

### train_db.json
Field | Type | Notes
---|---|---
trainID | string | Must be unique, current format: TR<4-digit>
day | string |
departure | string |
destination | string |
leaveAt | string | HH:MM
arriveBy | string | HH:MM
duration | string |
price | string |

### hospital_meta.json
Field | Type | Notes
---|---|---
hospital_id | string | Optional id for the hospital (e.g., hospital_0)
name | string | Hospital name
address | string |
phone | string |
postcode | string | lowercase, no spaces (e.g., cb21ab)
location | list[float] | [lat, lon]

### hospital_db.json
Field | Type | Notes
---|---|---
id | string | Must be unique, recommended format: hospital_<num>
department | string |
phone | string |
address | string |
postcode | string | lowercase, no spaces (e.g., cb21ab)
location | list[float] | [lat, lon]

### police_db.json
Field | Type | Notes
---|---|---
id | string | Must be unique, recommended format: police_<num>
name | string |
address | string |
phone | string |
postcode | string | lowercase, no spaces (e.g., cb21ab)
location | list[float] | [lat, lon]

### taxi_db.json
Field | Type | Notes
---|---|---
taxi_id | string | Must be unique, recommended format: taxi_<num>
car_type | string |
color | string |
phone | string |
capacity | int |
accepts_reservations | string | yes/no
base_fare | int | Base fare for a trip
price_per_km | int | Per-kilometer fare

### users.json
Field | Type | Notes
---|---|---
contacts | list | Contact entries
contacts[].name | string |
contacts[].phone | string |
contacts[].balance | number | Remaining balance for payments (float allowed)
contacts[].bookings | list | Booking index entries {domain, booking_id, status}

## State Schemas (Type-Level State)

Date keys MUST use `YYYY-MM-DD` and each state file should cover at least 7
consecutive days. `date_range` defines the coverage window.

### hotel_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
calendar | map | calendar[date] -> weekday (monday..sunday)
room_types | map | room_types[hotel_id][room_type] -> {capacity, min_price}
inventory | map | inventory[hotel_id][date][room_type] -> int
daily_prices | map | daily_prices[hotel_id][date][room_type] -> price (integer)
bookings | list | booking entries (booking_id, reference, hotel_id, check_in_date, nights, room_request, people, total_price, payment_history, status, guest_info{contact_name,contact_phone}; guest_info 用作支付联系人)

### restaurant_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
calendar | map | calendar[date] -> weekday (monday..sunday)
table_inventory | map | table_inventory[rest_id][date][slot] -> {tables_2,tables_4,tables_6,tables_10}; slot in {lunch,dinner}
bookings | list | booking entries (booking_id, reference, rest_id, date, time, slot, people, table_type, contact_name, contact_phone, special_requests, status)

### train_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
calendar | map | calendar[date] -> weekday (monday..sunday)
classes | list | ["standard","first","business"]
seat_positions_by_class | map | seat letters per class, e.g. standard=[A,B,C,D], first=[A,D]
seat_map_by_class | map | seat positions per class, e.g. {standard:{A:window}, first:{A:window+aisle}}
seat_inventory | map | seat_inventory[train_id][date][class][seat] -> int
bookings | list | booking entries (booking_id, reference, train_id, date, class, people, contact_name, contact_phone, seat_preference, seat_requests, preference_satisfied, seat_assignments, passenger_names, total_price, payment_history, status)

### taxi_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
calendar | map | calendar[date] -> weekday (monday..sunday)
driver_shifts | map | driver_shifts[taxi_id][date] -> {start,end}; missing date means off
allowed_taxi_ids | list | optional allowlist; if set, only these taxis are considered
bookings | list | booking entries (booking_id, reference, taxi_id, pickup_place_id, dropoff_place_id, date, time, people, distance_km, estimated_fare, contact_name, contact_phone, payment_history, status)

## In-Memory State

### attraction_state (no JSON file)
Field | Type | Notes
---|---|---
bookings | list | booking entries (booking_id, reference, attraction_id, date, people, contact_name, contact_phone, total_price, payment_history, status)
