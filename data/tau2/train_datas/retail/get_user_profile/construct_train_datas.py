import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
from data.tau2.train_datas.utils import Task, Action
import json
from tqdm import tqdm
from data.tau2.train_datas.retail.get_user_profile_prompt import prompt
from data.tau2.train_datas.retail.tasks_train import TASKS_TRAIN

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
            
train_datas = []
for i in range(len(TASKS_TRAIN)):
    task = TASKS_TRAIN[i]
    instruction = task.instruction
    actions = task.actions
    prompt_filled = prompt.replace("{{gold_actions}}", str(actions)).replace("{{draft_user_profile}}", instruction)
    train_datas.append({"input": prompt_filled, "output": ""})
dump_json(train_datas, "data/tau2/train_datas/retail/train.jsonl", line_by_line=True)