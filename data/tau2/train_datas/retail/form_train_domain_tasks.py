import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
from data.tau2.train_datas.utils import Task, Action, load_json, dump_json
import json


from data.tau2.train_datas.retail.tasks_dev import TASKS_DEV
from data.tau2.train_datas.retail.tasks_train import TASKS_TRAIN

# print("Possible Action Tools:")

# example = {
#     "id": "0",
#     "description": {
#         "purpose": null,
#         "relevant_policies": null,
#         "notes": null
#     },
#     "user_scenario": {
#         "persona": null,
#         "instructions": {
#             "task_instructions": "You are detail-oriented and want to make sure everything is addressed in one go.",
#             "domain": "retail",
#             "reason_for_call": "You received your order #W2378156 and wish to exchange the mechanical keyboard for a similar one but with clicky switches and the smart thermostat for one compatible with Google Home instead of Apple HomeKit. If there is no keyboard that is clicky, RGB backlight, full size, you'd go for no backlight.",
#             "known_info": "You are Yusuf Rossi in zip code 19122.",
#             "unknown_info": "You do not remember your email address."
#         }
#     },
#     "initial_state": null,
#     "evaluation_criteria": {
#         "actions": [
#             {
#                 "action_id": "0_0",
#                 "name": "find_user_id_by_name_zip",
#                 "arguments": {
#                     "first_name": "Yusuf",
#                     "last_name": "Rossi",
#                     "zip": "19122"
#                 },
#                 "info": null
#             },
#             {
#                 "action_id": "0_1",
#                 "name": "get_order_details",
#                 "arguments": {
#                     "order_id": "#W2378156"
#                 },
#                 "info": null
#             },
#             {
#                 "action_id": "0_2",
#                 "name": "get_product_details",
#                 "arguments": {
#                     "product_id": "1656367028"
#                 },
#                 "info": null
#             },
#             {
#                 "action_id": "0_3",
#                 "name": "get_product_details",
#                 "arguments": {
#                     "product_id": "4896585277"
#                 },
#                 "info": null
#             },
#             {
#                 "action_id": "0_4",
#                 "name": "exchange_delivered_order_items",
#                 "arguments": {
#                     "order_id": "#W2378156",
#                     "item_ids": [
#                         "1151293680",
#                         "4983901480"
#                     ],
#                     "new_item_ids": [
#                         "7706410293",
#                         "7747408585"
#                     ],
#                     "payment_method_id": "credit_card_9513926"
#                 },
#                 "info": null
#             }
#         ],
#         "communicate_info": [],
#         "nl_assertions": null
#     }
# },

structure_user_profiles = load_json("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau-bench/pred_results/OpenAI/GPT4.1-mini/structure_user_profile/retail/test.pred", line_by_line=True)
json_user_profiles = []
for i in range(len(structure_user_profiles)):
    profiles = structure_user_profiles[i]["text"]
    assert profiles.startswith("### JSON OUTPUT:")
    json_profile = profiles.split("### JSON OUTPUT:")[-1].strip()
    json_user_profiles.append(json.loads(json_profile))
print("Structured User Profile Example 1:")
print(json_user_profiles[0])
    
constructed_train_datas = []
for idx, (profile, task) in enumerate(zip(json_user_profiles, TASKS_TRAIN)):
    data = {
        "id": str(idx),
        "description": {
            "purpose": None,
            "relevant_policies": None,
            "notes": None
        },
    }
    user_scenarios = {
        "persona": None,
        "instructions": {
            "task_instructions": profile["task_instructions"],
            "domain": "retail_train",
            "reason_for_call": profile["reason_for_call"],
            "known_info": profile["known_info"],
            "unknown_info": None
        }
    }
    data["user_scenario"] = user_scenarios
    data["initial_state"] = None
    data["evaluation_criteria"] = {}
    
    actions = []
    for j, action in enumerate(TASKS_TRAIN[idx].actions):
        actions.append({
            "action_id": f"{idx}_{j}",
            "name": action.name,
            "arguments": action.kwargs,
            "info": None
        })
    data["evaluation_criteria"]["actions"] = actions
    data["evaluation_criteria"]["communicate_info"] = []
    data["evaluation_criteria"]["nl_assertions"] = None
    constructed_train_datas.append(data)

with open("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail_train/tasks.json", "w") as f:
    json.dump(constructed_train_datas, f, indent=4)
    
splits = {
    "train": list(range(0, 500)),
    "base": list(range(0, 500))
}
with open("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail_train/split_tasks.json", "w") as f:
    json.dump(splits, f, indent=4)