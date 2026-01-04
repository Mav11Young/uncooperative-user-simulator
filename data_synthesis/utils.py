import json
from tqdm import tqdm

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
