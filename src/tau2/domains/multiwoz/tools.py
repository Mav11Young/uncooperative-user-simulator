import json
from typing import Dict
from tau2.domains.multiwoz.data_model import (
    MultiWOZDB,
    Restaurant,
    Hotel,
    Attraction,
    Train,
    Taxi,
    Hospital,
    HospitalMeta,
    Police,
    Contact,
)
from tau2.domains.multiwoz.utils import (
    RESTAURANT_DB_PATH,
    HOTEL_DB_PATH,
    ATTRACTION_DB_PATH,
    TRAIN_DB_PATH,
    TAXI_DB_PATH,
    HOSPITAL_DB_PATH,
    HOSPITAL_META_PATH,
    POLICE_DB_PATH,
    USERS_DB_PATH,
    HOTEL_STATE_PATH,
    RESTAURANT_STATE_PATH,
    TRAIN_STATE_PATH,
    TAXI_STATE_PATH,
    ATTRACTION_STATE_PATH,
    contact_key,
    normalize_contact_bookings,
)
from tau2.domains.multiwoz.hotel_tools import HotelTools
from tau2.domains.multiwoz.restaurant_tools import RestaurantTools
from tau2.domains.multiwoz.train_tools import TrainTools
from tau2.domains.multiwoz.taxi_tools import TaxiTools
from tau2.domains.multiwoz.attraction_tools import AttractionTools
from tau2.domains.multiwoz.geo_tools import GeoTools
from tau2.domains.multiwoz.public_service_tools import PublicServiceTools


def load_db() -> MultiWOZDB:
    def load_json_list(path):
        if path.exists():
            with open(path, "r") as f:
                return json.load(f)
        return []

    def load_json_obj(path):
        if path.exists():
            with open(path, "r") as f:
                return json.load(f)
        return {}

    contacts_payload = load_json_obj(USERS_DB_PATH)
    contacts: Dict[str, Contact] = {}
    for contact_data in contacts_payload.get("contacts", []):
        contact_data["bookings"] = normalize_contact_bookings(
            contact_data.get("bookings", [])
        )
        contact = Contact(**contact_data)
        key = contact_key(contact.name, contact.phone)
        if key in contacts:
            raise ValueError(
                f"Duplicate contact entry for {contact.name} {contact.phone}"
            )
        contacts[key] = contact

    hospital_meta_payload = load_json_obj(HOSPITAL_META_PATH)
    hospital_meta = (
        HospitalMeta(**hospital_meta_payload) if hospital_meta_payload else None
    )

    hotel_state = load_json_obj(HOTEL_STATE_PATH)
    restaurant_state = load_json_obj(RESTAURANT_STATE_PATH)
    train_state = load_json_obj(TRAIN_STATE_PATH)
    taxi_state = load_json_obj(TAXI_STATE_PATH)
    attraction_state = load_json_obj(ATTRACTION_STATE_PATH)

    return MultiWOZDB(
        restaurants=[Restaurant(**item) for item in load_json_list(RESTAURANT_DB_PATH)],
        hotels=[Hotel(**item) for item in load_json_list(HOTEL_DB_PATH)],
        attractions=[Attraction(**item) for item in load_json_list(ATTRACTION_DB_PATH)],
        trains=[Train(**item) for item in load_json_list(TRAIN_DB_PATH)],
        taxis=[Taxi(**item) for item in load_json_list(TAXI_DB_PATH)],
        hospitals=[Hospital(**item) for item in load_json_list(HOSPITAL_DB_PATH)],
        hospital_meta=hospital_meta,
        police=[Police(**item) for item in load_json_list(POLICE_DB_PATH)],
        contacts=contacts,
        hotel_state=hotel_state,
        restaurant_state=restaurant_state,
        train_state=train_state,
        taxi_state=taxi_state,
        attraction_state=attraction_state,
    )


class MultiWOZTools(
    HotelTools,
    RestaurantTools,
    TrainTools,
    TaxiTools,
    GeoTools,
    AttractionTools,
    PublicServiceTools,
):
    """Tools for querying the MultiWOZ database."""

    db: MultiWOZDB

    def __init__(self, db: MultiWOZDB) -> None:
        super().__init__(db)
