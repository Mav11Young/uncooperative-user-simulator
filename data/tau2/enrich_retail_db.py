import json
import random
import string
from faker import Faker
import uuid

# 初始化 Faker
fake = Faker('en_US')

# ================= 配置区域 =================
# 请在此处填入 retail_curr_user_ids.json 中的列表
# 这是一个示例，请替换为你实际的测试集 user_id 列表
RETAIL_CURR_USER_IDS = json.load(open('data_synthesis/retail_curr_user_ids.json', 'r', encoding='utf-8'))

INPUT_FILE = 'data/tau2/domains/retail/db.json.bak'
OUTPUT_FILE = 'data/tau2/domains/retail/db.json'
NEW_USER_COUNT = 500
NEW_ORDER_COUNT = 2000
NEW_USER_WEIGHT = 5
# ===========================================

def load_db(filepath):
    with open(filepath, 'r', encoding='utf-8') as f:
        return json.load(f)

def save_db(data, filepath):
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=4)

def generate_unique_user_id(existing_ids, first_name, last_name):
    while True:
        # 模拟 db.json 中的命名风格: name_surname_digits
        suffix = ''.join(random.choices(string.digits, k=4))
        user_id = f"{first_name.lower()}_{last_name.lower()}_{suffix}"
        if user_id not in existing_ids:
            return user_id

def generate_payment_method():
    pm_type = random.choice(['credit_card', 'paypal', 'gift_card'])
    pm_id = f"{pm_type}_{''.join(random.choices(string.digits, k=7))}"

    if pm_type == 'credit_card':
        return pm_id, {
            "source": "credit_card",
            "id": pm_id,
            "brand": random.choice(["visa", "mastercard", "amex"]),
            "last_four": ''.join(random.choices(string.digits, k=4))
        }
    elif pm_type == 'paypal':
        return pm_id, {
            "source": "paypal",
            "id": pm_id
        }
    else: # gift_card
        return pm_id, {
            "source": "gift_card",
            "id": pm_id,
            "balance": round(random.uniform(10.0, 200.0), 2)
        }

def generate_user_profile(existing_user_ids):
    first_name = fake.first_name()
    last_name = fake.last_name()
    user_id = generate_unique_user_id(existing_user_ids, first_name, last_name)
    
    # 生成 1-3 个支付方式
    payment_methods = {}
    exists_pm_types = set()
    for _ in range(random.randint(1, 3)):
        pm_id, pm_data = generate_payment_method()
        if pm_data['source'] in exists_pm_types:
            continue
        exists_pm_types.add(pm_data['source'])
        payment_methods[pm_id] = pm_data

    apartment = random.choice(["Suite", "Apt", "Unit"])
    user = {
        "user_id": user_id,
        "name": {
            "first_name": first_name,
            "last_name": last_name
        },
        "address": {
            "address1": f"{fake.building_number()} {fake.street_name()}",
            "address2": f"{apartment} {fake.building_number()}",
            "city": fake.city(),
            "country": "USA",
            "state": fake.state_abbr(),
            "zip": fake.zipcode()
        },
        "email": f"{first_name.lower()}.{last_name.lower()}{random.randint(1000,9999)}@example.com",
        "payment_methods": payment_methods,
        "orders": [],
        "source": "synthetic"
    }
    return user_id, user

def generate_order_id(existing_order_ids):
    while True:
        # 格式 #W + 7位数字
        oid = "#W" + ''.join(random.choices(string.digits, k=7))
        if oid not in existing_order_ids:
            return oid

def get_product_variants(products_db):
    """将所有产品变体扁平化，方便随机抽取"""
    items_pool = []
    for pid, p_info in products_db.items():
        p_name = p_info['name']
        for vid, v_info in p_info['variants'].items():
            # 只有有货的才能买？db里有些false的，为了仿真我们允许包含，或者你可以加 if v_info['available']
            items_pool.append({
                "product_id": pid,
                "item_id": vid,
                "name": p_name,
                "price": v_info['price'],
                "options": v_info['options']
            })
    return items_pool

def main():
    print(f"Loading {INPUT_FILE}...")
    db = load_db(INPUT_FILE)
    
    products = db.get("products", {})
    users = db.get("users", {})
    orders = db.get("orders", {}) # 假设orders是顶层key，如果不是代码需调整
    
    if not orders and "orders" not in db:
        # 如果db中没有顶层orders，尝试检查数据结构。
        # 根据你的描述，users里有order list，应该有一个存储order详情的地方。
        # 如果原始json没有顶层orders key，我们将创建一个。
        db["orders"] = {}
        orders = db["orders"]

    # 准备辅助集合
    existing_user_ids = set(users.keys())
    existing_order_ids = set(orders.keys())
    items_pool = get_product_variants(products)
    
    # 1. 生成 500 个新用户
    print(f"Generating {NEW_USER_COUNT} new users...")
    new_users_ids = []
    for _ in range(NEW_USER_COUNT):
        uid, u_data = generate_user_profile(existing_user_ids)
        users[uid] = u_data
        existing_user_ids.add(uid)
        new_users_ids.append(uid)
    
    old_eligible_users = [uid for uid in users.keys() if uid not in RETAIL_CURR_USER_IDS and uid not in new_users_ids]
    
    if not old_eligible_users and not new_users_ids:
        raise ValueError("No eligible users found! Please check your RETAIL_CURR_USER_IDS list.")

    # 构造抽样总体和权重
    # 总体 = 新用户列表 + 合格老用户列表
    population = new_users_ids + old_eligible_users
    # 权重 = [新用户权重] * 新用户数量 + [1] * 老用户数量
    weights = [NEW_USER_WEIGHT] * len(new_users_ids) + [1] * len(old_eligible_users)

    print(f"Generating {NEW_ORDER_COUNT} new orders (New User Weight: {NEW_USER_WEIGHT}x)...")
    for _ in range(NEW_ORDER_COUNT):
        # 随机选择一个用户
        target_user_id = random.choices(population, weights=weights, k=1)[0]
        target_user = users[target_user_id]
        
        # === 地址逻辑 ===
        # 如果该用户目前没有订单，必须使用默认地址
        # 否则随机：80%几率使用默认地址，20%几率生成新地址
        if len(target_user['orders']) == 0:
            shipping_address = target_user['address'].copy()
        else:
            if random.random() < 0.8:
                shipping_address = target_user['address'].copy()
            else:
                apartment = random.choice(["Suite", "Apt", "Unit"])
                shipping_address = {
                    "address1": fake.street_address(),
                    "address2": f"{apartment} {fake.building_number()}",
                    "city": fake.city(),
                    "country": "USA",
                    "state": fake.state_abbr(),
                    "zip": fake.zipcode()
                }
        
        # === 商品选择 ===
        # 随机买 1 到 5 个商品
        num_items = random.randint(1, 5)
        selected_items_raw = random.choices(items_pool, k=num_items)
        
        order_items = []
        total_amount = 0.0
        
        item_ids_for_fulfillment = []
        exists_product_ids = set()
        for item in selected_items_raw:
            if item['product_id'] in exists_product_ids:
                # 同一订单中不重复购买同一产品的不同变体
                continue
            exists_product_ids.add(item['product_id'])
            price = item['price']
            total_amount += price
            order_items.append({
                "name": item['name'],
                "product_id": item['product_id'],
                "item_id": item['item_id'],
                "price": price,
                "options": item['options']
            })
            item_ids_for_fulfillment.append(item['item_id'])
            
        total_amount = round(total_amount, 2)
        
        # === 支付信息 ===
        # 从用户已有的支付方式中选一个
        user_pms = list(target_user['payment_methods'].keys())
        if not user_pms:
            # 极少数情况如果没有支付方式，补一个
            pm_id, pm_data = generate_payment_method()
            target_user['payment_methods'][pm_id] = pm_data
            user_pms.append(pm_id)
            
        selected_pm_id = random.choice(user_pms)
        
        # === 订单状态与生成 ===
        order_id = generate_order_id(existing_order_ids)
        status = random.choice(["pending", "delivered"])
        
        fulfillments = []
        if status == "delivered":
            # 生成物流信息
            tracking_id = "".join(random.choices(string.digits, k=12))
            fulfillments.append({
                "tracking_id": [tracking_id],
                "item_ids": item_ids_for_fulfillment
            })
            
        new_order = {
            "order_id": order_id,
            "user_id": target_user_id,
            "address": shipping_address,
            "items": order_items,
            "status": status,
            "fulfillments": fulfillments,
            "payment_history": [
                {
                    "transaction_type": "payment",
                    "amount": total_amount,
                    "payment_method_id": selected_pm_id
                }
            ],
            "source": "synthetic"
        }
        
        # === 更新数据库 ===
        # 1. 添加到 orders 字典
        orders[order_id] = new_order
        existing_order_ids.add(order_id)
        
        # 2. 关联到 user 的 orders 列表
        target_user['orders'].append(order_id)

    # 保存
    print(f"Saving enriched database to {OUTPUT_FILE}...")
    save_db(db, OUTPUT_FILE)
    print("Done!")

if __name__ == "__main__":
    main()