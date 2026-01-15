import json
from typing import List, Optional, Any, Dict
from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import (
    MultiWOZDB, Restaurant, Hotel, Attraction, Train, Hospital, Police, User
)
from tau2.domains.multiwoz.utils import (
    RESTAURANT_DB_PATH, HOTEL_DB_PATH, ATTRACTION_DB_PATH,
    TRAIN_DB_PATH, HOSPITAL_DB_PATH, POLICE_DB_PATH, USERS_DB_PATH
)

def load_db() -> MultiWOZDB:
    def load_json_list(path):
        if path.exists():
            with open(path, 'r') as f:
                return json.load(f)
        return []

    def load_json_obj(path):
        if path.exists():
            with open(path, 'r') as f:
                return json.load(f)
        return {}

    users_payload = load_json_obj(USERS_DB_PATH)
    users = {
        user_id: User(**user_data)
        for user_id, user_data in users_payload.get("users", {}).items()
    }

    return MultiWOZDB(
        restaurants=[Restaurant(**item) for item in load_json_list(RESTAURANT_DB_PATH)],
        hotels=[Hotel(**item) for item in load_json_list(HOTEL_DB_PATH)],
        attractions=[Attraction(**item) for item in load_json_list(ATTRACTION_DB_PATH)],
        trains=[Train(**item) for item in load_json_list(TRAIN_DB_PATH)],
        hospitals=[Hospital(**item) for item in load_json_list(HOSPITAL_DB_PATH)],
        police=[Police(**item) for item in load_json_list(POLICE_DB_PATH)],
        users=users,
    )

class MultiWOZTools(ToolKitBase):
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
    def find_hotel(
        self,
        name: Optional[str] = None,
        area: Optional[str] = None,
        internet: Optional[str] = None,
        parking: Optional[str] = None,
        pricerange: Optional[str] = None,
        stars: Optional[str] = None,
        type: Optional[str] = None,
    ) -> List[Hotel]:
        """Find hotels matching the given criteria.
        
        Args:
            name: The name of the hotel.
            area: The area (centre, east, north, south, west).
            internet: Whether it has internet (yes, no).
            parking: Whether it has parking (yes, no).
            pricerange: The price range (cheap, moderate, expensive).
            stars: Star rating.
            type: Type of accommodation (hotel, guesthouse).
        """
        return self._filter_items(
            self.db.hotels,
            name=name, area=area, internet=internet,
            parking=parking, pricerange=pricerange,
            stars=stars, type=type
        )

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
            name=name, area=area, food=food, pricerange=pricerange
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
        return self._filter_items(
            self.db.attractions,
            name=name, area=area, type=type
        )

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
        # Train logic is slightly more complex due to time comparison
        # implementing simplified exact match for now, ideally needs time comparison
        # For MultiWOZ simple string match often works if data is normalized, 
        # but for times we usually need logic.
        # Let's stick to simple filtering first to get it running.
        
        candidates = self._filter_items(
            self.db.trains,
            departure=departure, destination=destination, day=day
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
    def book_hotel(self, name: str, day: str, stay: str, people: str) -> str:
        """Book a hotel. Returns a reference number."""
        # Mock booking logic
        return "REF_HOTEL_123"

    @is_tool(ToolType.WRITE)
    def book_restaurant(self, name: str, day: str, time: str, people: str) -> str:
        """Book a restaurant. Returns a reference number."""
        return "REF_REST_123"

    @is_tool(ToolType.WRITE)
    def book_train(self, trainID: str, people: str) -> str:
        """Book a train. Returns a reference number."""
        return "REF_TRAIN_123"
