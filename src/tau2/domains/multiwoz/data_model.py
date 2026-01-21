from typing import List, Optional, Dict, Any, Union
from pydantic import BaseModel, Field

class Payment(BaseModel):
    payment_id: str
    amount: int

class Contact(BaseModel):
    name: str
    phone: str
    balance: float
    bookings: List[Dict[str, Any]] = Field(default_factory=list)

class Restaurant(BaseModel):
    id: Union[str, int]
    name: str
    address: Optional[str] = None
    area: Optional[str] = None
    food: Optional[str] = None
    phone: Optional[str] = None
    postcode: Optional[str] = None
    pricerange: Optional[str] = None
    type: Optional[str] = None
    introduction: Optional[str] = None
    location: Optional[List[float]] = None
    signature: Optional[str] = None
    table_types: Optional[List[int]] = None
    open_hours: Optional[Dict[str, List[Dict[str, str]]]] = None
    accepts_reservations: Optional[str] = None

class Hotel(BaseModel):
    id: Union[str, int]
    name: str
    address: Optional[str] = None
    area: Optional[str] = None
    internet: Optional[str] = None
    parking: Optional[str] = None
    phone: Optional[str] = None
    postcode: Optional[str] = None
    price: Optional[Dict[str, str]] = None
    pricerange: Optional[str] = None
    stars: Optional[str] = None
    takesbookings: Optional[str] = None
    type: Optional[str] = None
    location: Optional[List[float]] = None
    breakfast_included: Optional[str] = None
    checkout_time: Optional[str] = None

class Attraction(BaseModel):
    id: Union[str, int]
    name: str
    address: Optional[str] = None
    area: Optional[str] = None
    entrance_fee: Optional[str] = None
    phone: Optional[str] = None
    postcode: Optional[str] = None
    type: Optional[str] = None
    location: Optional[List[float]] = None
    openhours: Optional[str] = None
    accepts_reservations: Optional[str] = None

class Train(BaseModel):
    trainID: str
    day: Optional[str] = None
    departure: Optional[str] = None
    destination: Optional[str] = None
    leaveAt: Optional[str] = None
    arriveBy: Optional[str] = None
    duration: Optional[str] = None
    price: Optional[str] = None

class Taxi(BaseModel):
    taxi_id: str
    car_type: Optional[str] = None
    color: Optional[str] = None
    phone: Optional[str] = None
    capacity: Optional[int] = None
    accepts_reservations: Optional[str] = None
    base_fare: Optional[int] = None
    price_per_km: Optional[int] = None

class Hospital(BaseModel):
    id: Union[str, int]
    department: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    postcode: Optional[str] = None
    location: Optional[List[float]] = None

class HospitalMeta(BaseModel):
    hospital_id: Optional[str] = None
    name: str
    address: Optional[str] = None
    phone: Optional[str] = None
    postcode: Optional[str] = None
    location: Optional[List[float]] = None

class Police(BaseModel):
    id: Union[str, int]
    name: str
    address: Optional[str] = None
    phone: Optional[str] = None
    department: Optional[str] = None
    postcode: Optional[str] = None
    location: Optional[List[float]] = None

class MultiWOZDB(BaseModel):
    restaurants: List[Restaurant] = Field(default_factory=list)
    hotels: List[Hotel] = Field(default_factory=list)
    attractions: List[Attraction] = Field(default_factory=list)
    trains: List[Train] = Field(default_factory=list)
    taxis: List[Taxi] = Field(default_factory=list)
    hospitals: List[Hospital] = Field(default_factory=list)
    hospital_meta: Optional[HospitalMeta] = None
    police: List[Police] = Field(default_factory=list)
    contacts: Dict[str, Contact] = Field(default_factory=dict)
    hotel_state: Dict[str, Any] = Field(default_factory=dict)
    restaurant_state: Dict[str, Any] = Field(default_factory=dict)
    train_state: Dict[str, Any] = Field(default_factory=dict)
    taxi_state: Dict[str, Any] = Field(default_factory=dict)
    attraction_state: Dict[str, Any] = Field(default_factory=dict)
