import json
from tau2.domains.retail.data_model import RetailDB

curr_retail_task_file = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail/tasks.json"
db_file = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail/db.json"
curr_retail_tasks = json.load(open(curr_retail_task_file, 'r', encoding='utf-8'))
db = RetailDB.load(db_file)

def find_user_id_by_name_zip(
    first_name: str, last_name: str, zip: str
) -> str:
    """Find user id by first name, last name, and zip code. If the user is not found, the function
    will return an error message. By default, find user id by email, and only call this function
    if the user is not found by email or cannot remember email.

    Args:
        first_name: The first name of the customer, such as 'John'.
        last_name: The last name of the customer, such as 'Doe'.
        zip: The zip code of the customer, such as '12345'.

    Returns:
        str: The user id if found, otherwise an error message.

    Raises:
        ValueError: If the user is not found.
    """
    for user_id, user in db.users.items():
        if (
            user.name.first_name.lower() == first_name.lower()
            and user.name.last_name.lower() == last_name.lower()
            and user.address.zip == zip
        ):
            return user_id
    raise ValueError("User not found")

def find_user_id_by_email(email: str) -> str:
    """Find user id by email. If the user is not found, the function will return an error message.

    Args:
        email: The email of the user, such as 'something@example.com'.

    Returns:
        str: The user id if found, otherwise an error message.

    Raises:
        ValueError: If the user is not found.
    """
    for user_id, user in db.users.items():
        if user.email.lower() == email.lower():
            return user_id
    raise ValueError("User not found")

curr_users = set()
for task in curr_retail_tasks:
    try:
        act = task["evaluation_criteria"]['actions'][0]
        if act["name"] in ['find_user_id_by_email', 'find_user_id_by_name_zip']:
            if act["name"] == 'find_user_id_by_email':
                user_id = find_user_id_by_email(**act["arguments"])
                curr_users.add(user_id)
            else:
                user_id = find_user_id_by_name_zip(**act["arguments"])
                curr_users.add(user_id)
        elif act["name"] in ['modify_pending_order_items', 'cancel_pending_order', 'return_delivered_order_items', 'exchange_delivered_order_items', 'modify_pending_order_address']:
            order_id = act["arguments"]['order_id']
            order = db.orders.get(order_id)
            user_id = order.user_id
            curr_users.add(user_id)
        else:
            print(f"Unknown action {act['name']} in task {task['id']}")
            continue
    except Exception as e:
        print(f"Error processing task {task['id']}: {e}")
        continue

json.dump(list(curr_users), open("data_synthesis/retail_curr_user_ids.json", 'w', encoding='utf-8'))