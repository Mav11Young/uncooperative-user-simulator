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
            
text_user_profiles = load_json("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau-bench/pred_results/OpenAI/GPT4.1-mini/user_profile/retail_train/test.pred", line_by_line=True)
train_datas = []
for i in range(len(text_user_profiles)):
    text = text_user_profiles[i]["text"]
    assert "Refined User Profile:" in text
    text_user_profile = text.split("Refined User Profile:")[-1].strip()
    prompt_filled = prompt.replace("{{input_text_profile}}", str(text_user_profile))
    train_datas.append({"input": prompt_filled, "output": ""})
dump_json(train_datas, "data/tau2/train_datas/retail/structure_user_profile/data_for_extraction/retail_train/test.jsonl", line_by_line=True)