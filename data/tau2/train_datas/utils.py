# Copyright Sierra

from pydantic import BaseModel
from typing import List, Dict, Any, Optional, Union
import json
from tqdm import tqdm

RESPOND_ACTION_NAME = "respond"
RESPOND_ACTION_FIELD_NAME = "content"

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


class Action(BaseModel):
    name: str
    kwargs: Dict[str, Any]


class Task(BaseModel):
    user_id: str
    actions: List[Action]
    instruction: str
    outputs: List[str]


class RewardOutputInfo(BaseModel):
    r_outputs: float
    outputs: Dict[str, bool]


class RewardActionInfo(BaseModel):
    r_actions: float
    gt_data_hash: str


class RewardResult(BaseModel):
    reward: float
    info: Union[RewardOutputInfo, RewardActionInfo]
    actions: List[Action]


class SolveResult(BaseModel):
    reward: float
    messages: List[Dict[str, Any]]
    info: Dict[str, Any]
    total_cost: Optional[float] = None


class EnvInfo(BaseModel):
    task: Task
    source: Optional[str] = None
    user_cost: Optional[float] = None
    reward_info: Optional[RewardResult] = None


class EnvResponse(BaseModel):
    observation: str
    reward: float
    done: bool
    info: EnvInfo


class EnvResetResponse(BaseModel):
    observation: str
    info: EnvInfo


class EnvRunResult(BaseModel):
    task_id: int
    reward: float
    info: Dict[str, Any]
    traj: List[Dict[str, Any]]
    trial: int


class RunConfig(BaseModel):
    model_provider: str
    user_model_provider: str
    model: str
    user_model: str = "gpt-4o"
    num_trials: int = 1
    env: str = "retail"
    agent_strategy: str = "tool-calling"
    temperature: float = 0.0
    task_split: str = "test"
    start_index: int = 0
    end_index: int = -1
    task_ids: Optional[List[int]] = None
    log_dir: str = "results"
    max_concurrency: int = 1
    seed: int = 10
    shuffle: int = 0
    user_strategy: str = "llm"
    few_shot_displays_path: Optional[str] = None