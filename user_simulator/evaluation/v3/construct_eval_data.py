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
from user_simulator.evaluation.v3.eval_prompt import (
    FAITHFULNESS_CONSISTENCY_PROMPT_TEMPLATE,
    POLICY_ADHERENCE_PROMPT_TEMPLATE,
    GOAL_COMPLETION_PROGRESSION_PROMPT_TEMPLATE,
    FORMAT_PROTOCOL_PROMPT_TEMPLATE
)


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

# Define evaluation dimensions and their corresponding prompts
EVALUATION_DIMENSIONS = {
    "faithfulness_consistency": {
        "prompt_template": FAITHFULNESS_CONSISTENCY_PROMPT_TEMPLATE,
        "name": "Faithfulness & Consistency"
    },
    "policy_adherence": {
        "prompt_template": POLICY_ADHERENCE_PROMPT_TEMPLATE,
        "name": "Policy Adherence"
    },
    "goal_completion_progression": {
        "prompt_template": GOAL_COMPLETION_PROGRESSION_PROMPT_TEMPLATE,
        "name": "Goal Completion & Progression"
    },
    "format_protocol": {
        "prompt_template": FORMAT_PROTOCOL_PROMPT_TEMPLATE,
        "name": "Format & Protocol"
    }
}
    
if __name__ == "__main__":
    domain = "retail"
    tasks = load_tasks(domain, "base")
    print(f"Loaded {len(tasks)} tasks.")
    task_map = {t.id: t for t in tasks}
    user_llms = ["qwen-2.5-7b", "qwen-2.5-14b", "qwen-2.5-32b", "qwen-2.5-72b"]
    user_llms = ["qwen3-moe-30b", "qwen-2.5-14b", "qwen-2.5-72b"]
    # user_llms = ["qwen-2.5-72b"]
    
    agent_llm = "qwen3-moe-235b"
    user_simulators = ["user_simulator", "prompt_stack_user_simulator_v2", "prompt_stack_user_simulator_v3", "prompt_stack_user_simulator_tool_v0", "prompt_stack_user_simulator_tool_v1"]
    user_simulators = ["user_simulator", "prompt_stack_user_simulator_tool_v1"]
    user_simulators = ["prompt_stack_user_simulator_tool_v2"]
    trial = 2
    
    for user_llm in user_llms:
        for user_simulator in user_simulators:
            # 使用列表存储所有数据，支持同一task_id的多个trial
            all_data_items = []
            
            results_file = f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/simulations/Base-{domain}/trial_{trial}_llm_agent_{agent_llm}_{user_simulator}_{user_llm}_temperature0.2.json"
            result = Results.load(Path(results_file))
            result_df = result.to_df()
            
            for idx, row in result_df.iterrows():
                task_id = row['task_id']
                curr_trial = row['trial']
                
                # 如果curr_trial为None，默认设为0
                if curr_trial is None:
                    curr_trial = 0
                
                if task_id in task_map:
                    user_scenario = task_map[task_id].user_scenario
                else:
                    print(f"Warning: Task ID {task_id} not found in tasks.")
                    continue

                simulation = result.simulations[idx] 
                text_history = "\n".join(reformulate_messages(simulation.messages))

                # Generate 4 data items, one for each evaluation dimension
                for eval_dim, eval_config in EVALUATION_DIMENSIONS.items():
                    full_prompt = eval_config["prompt_template"].replace(
                        "{{USER_SCENARIO}}", str(user_scenario)).replace(
                        "{{CONVERSATION_HISTORY}}", text_history
                    )
                    
                    all_data_items.append({
                        "input": full_prompt,
                        "task_id": str(task_id),
                        "user_scenario": str(user_scenario),
                        "conversation_history": text_history,
                        "trial": int(curr_trial),
                        "evaluation_dimension": eval_dim,
                        "evaluation_dimension_name": eval_config["name"]
                    })

            # 按task_id、trial和evaluation_dimension排序
            all_data_items.sort(key=lambda x: (int(x['task_id']), x['trial'], x['evaluation_dimension']))
            
            output_path = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/data/eval_user_simulator/v3/Base-{domain}/trial_{trial}_llm_agent_{agent_llm}_{user_simulator}_{user_llm}_temperature0.2/test.jsonl"
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            dump_json(all_data_items, output_path, line_by_line=True)
            
            print(f"Saved evaluation data for user simulator {user_llm} to {output_path}.")
            print(f"Total {len(all_data_items)} data items saved (including all trials).")
        