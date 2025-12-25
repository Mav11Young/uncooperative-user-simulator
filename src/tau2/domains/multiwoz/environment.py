from typing import Optional, List
from tau2.environment.environment import Environment
from tau2.data_model.tasks import Task
from tau2.utils import load_file
from tau2.domains.multiwoz.data_model import MultiWOZDB
from tau2.domains.multiwoz.tools import MultiWOZTools, load_db
from tau2.domains.multiwoz.utils import MULTIWOZ_POLICY_PATH, MULTIWOZ_TASK_SET_PATH

def get_environment(
    db: Optional[MultiWOZDB] = None,
    solo_mode: bool = False,
) -> Environment:
    if db is None:
        db = load_db()
    
    tools = MultiWOZTools(db)
    
    policy = ""
    if MULTIWOZ_POLICY_PATH.exists():
        with open(MULTIWOZ_POLICY_PATH, "r") as fp:
            policy = fp.read()
            
    return Environment(
        domain_name="multiwoz",
        policy=policy,
        tools=tools,
    )

def get_tasks(task_split_name: Optional[str] = "base") -> List[Task]:
    # Load tasks from generated tasks.json
    if not MULTIWOZ_TASK_SET_PATH.exists():
        return []
        
    tasks_data = load_file(MULTIWOZ_TASK_SET_PATH)
    tasks = [Task.model_validate(task) for task in tasks_data]
    
    # Simple split logic: return all tasks for now as we haven't defined splits
    return tasks

