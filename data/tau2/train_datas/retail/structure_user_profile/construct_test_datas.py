import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json
from tqdm import tqdm
from data.tau2.train_datas.retail.structure_user_profile.structure_user_profile_prompt import prompt

def load_json(path, line_by_line=False):
    with open(path,'r',encoding="UTF-8") as f:
        if not line_by_line:
                result = json.load(f)
        else:
            lines = f.readlines()
            result = []
            for line in lines:
                result.append(json.loads(line.strip()))
    return result

def dump_json(obj, path, line_by_line=False):
    try:
        with open(path,'w',errors='replace') as f:
            if not line_by_line:
                json.dump(obj,f,indent=4,ensure_ascii=False)
            else:
                for line in tqdm(obj, desc="Dumping json: "):
                    f.write(json.dumps(line,ensure_ascii=False)+"\n")
    except Exception as e:
        print("Error when dumping json")
        print(e)
        for line in obj:
            print(line)
            exit()
            
domains = ["retail", "airline"]
for domain in domains:
    text_user_profiles = load_json(f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/{domain}/tasks.json")
    text_user_profiles = [task["user_scenario"]["instructions"] for task in text_user_profiles]
    refined_user_profiles = []
    for profile in text_user_profiles:
        if profile["unknown_info"]:
            refined_user_profiles.append(" ".join([profile["known_info"], profile["unknown_info"], profile["reason_for_call"], profile["task_instructions"]]))
        else:
            refined_user_profiles.append(" ".join([profile["known_info"], profile["reason_for_call"], profile["task_instructions"]]))
        
    train_datas = []
    for i in range(len(refined_user_profiles)):
        text_user_profile = refined_user_profiles[i].strip()
        prompt_filled = prompt.replace("{{input_text_profile}}", str(text_user_profile))
        train_datas.append({"input": prompt_filled, "output": ""})
    os.makedirs(f"data/tau2/train_datas/retail/structure_user_profile/data_for_extraction/{domain}", exist_ok=True)
    dump_json(train_datas, f"data/tau2/train_datas/retail/structure_user_profile/data_for_extraction/{domain}/test.jsonl", line_by_line=True)