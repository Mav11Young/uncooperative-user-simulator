# MultiWOZ Data Schema (Source of Truth)

This file records the canonical field formats for each DB and state file.
When any field is added/changed/removed, update this file.

## Static DB Schemas

### hotel_db.json
Field | Type | Notes
---|---|---
id | string/int | Must be globally unique
name | string |
address | string |
area | string | centre/east/north/south/west
internet | string | yes/no
parking | string | yes/no
phone | string |
postcode | string |
price | object | price breakdown (if used)
pricerange | string | cheap/moderate/expensive
stars | string/int |
takesbookings | string | yes/no
type | string | hotel/guesthouse
location | list[float] | [lat, lon]
n | any | Present in data; clarify or remove

### restaurant_db.json
Field | Type | Notes
---|---|---
id | string/int | Must be globally unique
name | string |
address | string |
area | string |
food | string |
phone | string |
postcode | string |
pricerange | string |
type | string |
introduction | string |
signature | string |
location | list[float] | [lat, lon]

### attraction_db.json
Field | Type | Notes
---|---|---
id | string/int | Must be globally unique
name | string |
address | string |
area | string |
phone | string |
postcode | string |
type | string |
location | list[float] | [lat, lon]
openhours | string |
entrance_fee | string | DB currently uses "entrance fee" key
pricerange | string | Present in data; unused today

### train_db.json
Field | Type | Notes
---|---|---
trainID | string | Must be unique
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
id | string/int | Must be unique
department | string |
phone | string |
address | string | Missing today
postcode | string | Missing today

### police_db.json
Field | Type | Notes
---|---|---
id | string/int | Must be unique
name | string |
address | string |
phone | string |
postcode | string | Missing today

### taxi_db.json
Field | Type | Notes
---|---|---
taxi_id | string | Must be unique
car_type | string |
color | string |
phone | string |
capacity | int | Optional

## State Schemas (Type-Level State)

Date keys MUST use `YYYY-MM-DD` and each state file should cover at least 7
consecutive days. `date_range` defines the coverage window.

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
