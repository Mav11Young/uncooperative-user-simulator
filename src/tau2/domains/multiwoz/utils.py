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
