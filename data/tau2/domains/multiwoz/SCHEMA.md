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
price | object | price breakdown (if used)
pricerange | string | cheap/moderate/expensive
stars | string/int |
takesbookings | string | yes/no
type | string | hotel/guesthouse
location | list[float] | [lat, lon]
room_catalog | list | per-hotel room types with {room_type, capacity, beds, base_price}; optional fields allowed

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
table_types | list | optional table capacities, e.g. [2,4,6]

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

### train_db.json
Field | Type | Notes
---|---|---
trainID | string | Must be unique, recommended format: train_<num>
day | string |
departure | string |
destination | string |
leaveAt | string | HH:MM
arriveBy | string | HH:MM
duration | string |
price | string |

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
capacity | int | Optional

## State Schemas (Type-Level State)

Date keys MUST use `YYYY-MM-DD` and each state file should cover at least 7
    consecutive days. `date_range` defines the coverage window. Time keys use
    HH:MM 24h format.

### hotel_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
inventory | map | inventory[hotel_id][date][room_type] -> int
room_types | map | room_types[room_type] -> {capacity,beds,base_price}
rate_overrides | map | rate_overrides[hotel_id][date][room_type] -> price
bookings | list | booking entries with reference/status

### restaurant_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
table_inventory | map | table_inventory[rest_id][date][time] -> {tables_2,...}
bookings | list | booking entries with reference/status

### train_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
seat_inventory | map | seat_inventory[train_id][date][class] -> int
delay | map | delay[train_id][date] -> minutes
cancelled | map | cancelled[train_id][date] -> bool
bookings | list | booking entries with reference/status

### taxi_state.json
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
assignments | list | active taxi jobs
driver_shifts | map | driver_shifts[vehicle_id] -> [{start,end}]
traffic_multiplier | map | traffic_multiplier[key] -> float

### attraction_state.json (optional)
Field | Type | Notes
---|---|---
date_range | object | {start_date, end_date} in YYYY-MM-DD
capacity_per_slot | map | capacity_per_slot[attraction_id][date][time] -> int
bookings | list | booking entries with reference/status
