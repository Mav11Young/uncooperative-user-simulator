import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json

from data.tau2.train_datas.utils import load_json, dump_json

domains = ["retail_train", "airline", "retail"]
source_data_path = "/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/OpenAI/GPT4.1/extract_user_profile"
target_data_path = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains"
for domain in domains:
    print(f"Processing domain: {domain}")
    gpt_file = f"{source_data_path}/{domain}/test.pred"
    target_file = f"{target_data_path}/{domain}/structured_user_goals.json"
    os.makedirs(f"{target_data_path}/{domain}", exist_ok=True)
    gpt_user_goals = load_json(gpt_file, line_by_line=True)
    reorganized_user_goals = {}
    for i, user_goal in enumerate(gpt_user_goals):
        try:
            user_goal = json.loads(user_goal["text"].replace("```json", "").replace("```","").strip())
            reorganized_user_goals[str(i)] = user_goal
        except:
            print(f"Error in parsing JSON {i}:")
            print(user_goal["text"].replace("```json", "").replace("```",""))
            exit(0)
    dump_json(reorganized_user_goals, target_file)