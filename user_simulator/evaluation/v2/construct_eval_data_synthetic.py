import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")

from tau2.data_model.tasks import Task
from typing import Optional
from tau2.registry import registry
from tau2.data_model.simulation import Results
from pathlib import Path
import json

from tau2.data_model.message import (
    Message,
    ToolMessage
)
from tau2.user.base import is_valid_user_history_message

from user_simulator.utils import load_json, dump_json
from user_simulator.evaluation.v2.eval_prompt import EVALUATION_PROMPT_TEMPLATE


def load_tasks(task_set_name: str, task_split_name: Optional[str] = None) -> list[Task]:
    """
    Loads the tasks for the given domain.
    """
    global registry
    task_loader = registry.get_tasks_loader(task_set_name)
    tasks = task_loader(task_split_name=task_split_name)
    return tasks

def is_successful(reward: float) -> bool:
    """
    Check if the reward is successful.
    """
    return (1 - 1e-6) <= reward <= (1 + 1e-6)

def reformulate_messages(messages: list[Message]) -> list[Message]:
    reformulated_messages = []
    for msg in messages:
        if is_valid_user_history_message(msg) and not isinstance(msg, ToolMessage):
            reformulated_messages.append(f"{msg.role.capitalize()}: {msg.content}")
    return reformulated_messages

if __name__ == "__main__":
    domain = "retail_synthetic"
    user_sizes = ["32b"]
    task_splits = ["easy", "medium", "hard", "expert"]
    # agent_llm = "qwen-2.5-32b"
    agent_llm = "qwen3-moe-30b"
    user_simulator = "user_simulator"
    # user_simulator = "prompt_stack_user_simulator_v2"
    
    for split in task_splits:
        tasks = load_tasks(domain, split)
        print(f"Loaded {len(tasks)} tasks.")
        task_map = {t.id: t for t in tasks}
        for size in user_sizes:
            data_for_all_tasks = {}
            
            results_file = f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/simulations/Base-{domain}-{split}/trial_5_llm_agent_{agent_llm}_{user_simulator}_qwen-2.5-{size}_temperature0.2.json"
            result = Results.load(Path(results_file))
            result_df = result.to_df()
            
            for idx, row in result_df.iterrows():
                task_id = row['task_id']
                
                if task_id in task_map:
                    user_scenario = task_map[task_id].user_scenario
                else:
                    print(f"Warning: Task ID {task_id} not found in tasks.")
                    continue

                simulation = result.simulations[idx] 
                text_history = "\n".join(reformulate_messages(simulation.messages))

                full_prompt = EVALUATION_PROMPT_TEMPLATE.replace(
                    "{{USER_SCENARIO}}", str(user_scenario)).replace(
                    "{{CONVERSATION_HISTORY}}", text_history
                )
                    
                data_for_all_tasks[task_id] = {
                    "input": full_prompt,
                    "task_id": str(task_id),
                    "user_scenario": str(user_scenario),
                    "conversation_history": text_history
                }

            output_path = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/data/eval_user_simulator/v2/agent_{agent_llm}-{user_simulator}_{size}/{domain}-{split}/test.jsonl"
            data_for_all_tasks = dict(sorted(data_for_all_tasks.items(), key=lambda item: int(item[0].split('_')[-1])))
            target_datas = list(data_for_all_tasks.values())
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            dump_json(target_datas, output_path, line_by_line=True)
            
            print(f"Saved evaluation data for user simulator size {size} to {output_path}.")