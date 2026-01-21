import os
import re
from pathlib import Path

# 获取当前文件所在目录的父级目录的父级目录... 找到项目根目录
# 假设结构是 src/tau2/domains/multiwoz/utils.py
# 数据在 data/tau2/domains/multiwoz/

MULTIWOZ_DATA_DIR = Path(os.environ.get("TAU2_DATA_DIR", "data")) / "tau2" / "domains" / "multiwoz"
MULTIWOZ_STATE_DIR = MULTIWOZ_DATA_DIR / "state"

RESTAURANT_DB_PATH = MULTIWOZ_DATA_DIR / "restaurant_db.json"
HOTEL_DB_PATH = MULTIWOZ_DATA_DIR / "hotel_db.json"
ATTRACTION_DB_PATH = MULTIWOZ_DATA_DIR / "attraction_db.json"
TRAIN_DB_PATH = MULTIWOZ_DATA_DIR / "train_db.json"
TAXI_DB_PATH = MULTIWOZ_DATA_DIR / "taxi_db.json"
HOSPITAL_DB_PATH = MULTIWOZ_DATA_DIR / "hospital_db.json"
HOSPITAL_META_PATH = MULTIWOZ_DATA_DIR / "hospital_meta.json"
POLICE_DB_PATH = MULTIWOZ_DATA_DIR / "police_db.json"
USERS_DB_PATH = MULTIWOZ_DATA_DIR / "users.json"
HOTEL_STATE_PATH = MULTIWOZ_STATE_DIR / "hotel_state.json"
RESTAURANT_STATE_PATH = MULTIWOZ_STATE_DIR / "restaurant_state.json"
TRAIN_STATE_PATH = MULTIWOZ_STATE_DIR / "train_state.json"
TAXI_STATE_PATH = MULTIWOZ_STATE_DIR / "taxi_state.json"
ATTRACTION_STATE_PATH = MULTIWOZ_STATE_DIR / "attraction_state.json"
MULTIWOZ_POLICY_PATH = MULTIWOZ_DATA_DIR / "policy.md"
MULTIWOZ_TASK_SET_PATH = MULTIWOZ_DATA_DIR / "tasks.json"


def contact_key(name: str, phone: str) -> str:
    clean_name = str(name).strip().lower()
    clean_phone = re.sub(r"\s+", "", str(phone)).strip().lower()
    return f"{clean_name}|{clean_phone}"


def infer_booking_domain(booking_id: str) -> str:
    if booking_id and "_booking_" in booking_id:
        return booking_id.split("_booking_")[0]
    return "unknown"


def normalize_contact_bookings(bookings):
    normalized = []
    for entry in bookings or []:
        if isinstance(entry, dict):
            booking_id = entry.get("booking_id")
            if not booking_id:
                continue
            domain = entry.get("domain") or infer_booking_domain(str(booking_id))
            status = entry.get("status") or "booked"
            normalized.append(
                {"domain": domain, "booking_id": str(booking_id), "status": status}
            )
        else:
            booking_id = str(entry)
            if not booking_id:
                continue
            normalized.append(
                {
                    "domain": infer_booking_domain(booking_id),
                    "booking_id": booking_id,
                    "status": "booked",
                }
            )
    return normalized


def add_contact_booking(contact, domain: str, booking_id: str, status: str = "booked") -> None:
    for entry in contact.bookings:
        if isinstance(entry, dict) and entry.get("booking_id") == booking_id:
            entry["domain"] = entry.get("domain") or domain
            entry["status"] = status
            return
    contact.bookings.append(
        {"domain": domain, "booking_id": booking_id, "status": status}
    )


def set_contact_booking_status(contact, booking_id: str, status: str) -> None:
    for entry in contact.bookings:
        if isinstance(entry, dict) and entry.get("booking_id") == booking_id:
            entry["status"] = status
            return
