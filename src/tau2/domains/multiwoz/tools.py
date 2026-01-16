import json
from typing import List, Optional, Any, Dict

from tau2.environment.toolkit import ToolType, is_tool
from tau2.domains.multiwoz.data_model import (
    MultiWOZDB,
    Restaurant,
    Hotel,
    Attraction,
    Train,
    Taxi,
    Hospital,
    Police,
    User,
)
from tau2.domains.multiwoz.utils import (
    RESTAURANT_DB_PATH,
    HOTEL_DB_PATH,
    ATTRACTION_DB_PATH,
    TRAIN_DB_PATH,
    TAXI_DB_PATH,
    HOSPITAL_DB_PATH,
    POLICE_DB_PATH,
    USERS_DB_PATH,
    HOTEL_STATE_PATH,
    RESTAURANT_STATE_PATH,
    TRAIN_STATE_PATH,
    TAXI_STATE_PATH,
    ATTRACTION_STATE_PATH,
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

    users_payload = load_json_obj(USERS_DB_PATH)
    users = {
        user_id: User(**user_data)
        for user_id, user_data in users_payload.get("users", {}).items()
    }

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
        police=[Police(**item) for item in load_json_list(POLICE_DB_PATH)],
        users=users,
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

    def _filter_items(self, items: List[Any], **kwargs) -> List[Any]:
        results = []
        for item in items:
            match = True
            for key, value in kwargs.items():
                if value is None:
                    continue
                item_val = getattr(item, key, None)
                if item_val is None:
                    match = False
                    break
                # Simple case-insensitive string matching
                if str(item_val).lower() != str(value).lower():
                    match = False
                    break
            if match:
                results.append(item)
        return results

    @is_tool(ToolType.READ)
    def find_restaurant(
        self,
        name: Optional[str] = None,
        area: Optional[str] = None,
        food: Optional[str] = None,
        pricerange: Optional[str] = None,
    ) -> List[Restaurant]:
        """Find restaurants matching the given criteria.

        Args:
            name: The name of the restaurant.
            area: The area (centre, east, north, south, west).
            food: The type of food (italian, chinese, etc.).
            pricerange: The price range (cheap, moderate, expensive).
        """
        return self._filter_items(
            self.db.restaurants,
            name=name,
            area=area,
            food=food,
            pricerange=pricerange,
        )

    @is_tool(ToolType.READ)
    def find_attraction(
        self,
        name: Optional[str] = None,
        area: Optional[str] = None,
        type: Optional[str] = None,
    ) -> List[Attraction]:
        """Find attractions matching the given criteria.

        Args:
            name: The name of the attraction.
            area: The area (centre, east, north, south, west).
            type: The type of attraction (museum, college, etc.).
        """
        return self._filter_items(self.db.attractions, name=name, area=area, type=type)

    @is_tool(ToolType.READ)
    def find_train(
        self,
        departure: Optional[str] = None,
        destination: Optional[str] = None,
        day: Optional[str] = None,
        leaveAt: Optional[str] = None,
        arriveBy: Optional[str] = None,
    ) -> List[Train]:
        """Find trains matching the given criteria.

        Args:
            departure: Departure station.
            destination: Destination station.
            day: Day of travel.
            leaveAt: Departure time (HH:MM). Finds trains leaving after this time.
            arriveBy: Arrival time (HH:MM). Finds trains arriving before this time.
        """
        candidates = self._filter_items(
            self.db.trains, departure=departure, destination=destination, day=day
        )

        results = []
        for train in candidates:
            valid = True
            if leaveAt and train.leaveAt and train.leaveAt < leaveAt:
                valid = False
            if arriveBy and train.arriveBy and train.arriveBy > arriveBy:
                valid = False
            if valid:
                results.append(train)
        return results

    @is_tool(ToolType.READ)
    def find_hospital(self, department: Optional[str] = None) -> List[Hospital]:
        """Find hospitals."""
        return self._filter_items(self.db.hospitals, department=department)

    @is_tool(ToolType.READ)
    def find_police(self) -> List[Police]:
        """Find police stations."""
        return self.db.police

    @is_tool(ToolType.WRITE)
    def book_restaurant(self, name: str, day: str, time: str, people: str) -> str:
        """Book a restaurant. Returns a reference number."""
        return "REF_REST_123"

    @is_tool(ToolType.WRITE)
    def book_train(self, trainID: str, people: str) -> str:
        """Book a train. Returns a reference number."""
        return "REF_TRAIN_123"
