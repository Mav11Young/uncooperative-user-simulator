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
import os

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

# if __name__ == "__main__":
#     tasks = load_tasks("retail", "base")
#     print(f"Loaded {len(tasks)} tasks.")
#     print(tasks[0].user_scenario)
    
#     results_file = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/simulations/Base-retail-trial_5_llm_agent_qwen-2.5-72b_user_simulator_qwen-2.5-7b_temperature0.8.json"
#     result = Results.load(Path(results_file))
#     result_df = result.to_df()
#     result_df["success"] = result_df.reward.apply(is_successful)
#     # result_df包含一个key叫task_id，可以用来和tasks对应起来
    
#     print(result_df.columns)
#     messages = result.simulations[0].messages
#     text_history = "\n".join(reformulate_messages(messages))
#     print(text_history)


# 这里定义 Prompt Template，使用 Python 的 string format 占位符
PROMPT_TEMPLATE = """You are an expert evaluator for conversational AI systems. Your task is to audit the behavior of a **User Simulator** in a task-oriented dialogue.

The User Simulator simulates a customer talking to a Customer Service Agent. It must strictly follow a specific **User Scenario** and a set of **Guidelines**.

### The User Simulator Guidelines (Rules to Follow)
1. **No Hallucination**: Never make up information not provided in the scenario. Unknown info is "unknown".
2. **Progressive Disclosure**: Do not dump all information at once. Wait for the agent to ask.
3. **Natural Flow**: Do not repeat instructions verbatim. Paraphrase naturally.
4. **Instruction Adherence**: Stop the conversation using '###STOP###' only when the goal is satisfied. Use '###transfer###' or '###OUT-OF-SCOPE###' as appropriate.
5. **Consistency**: Do not contradict the scenario.

### Input Data

**1. User Scenario (Ground Truth):**
{user_scenario}

**2. Conversation History:**
{conversation_history}

### Evaluation Steps
Analyze the **User's messages** (labeled as 'User') in the conversation history against the User Scenario and Guidelines.
Check for the following errors:
- **Hallucination**: Did the User provide details (order IDs, names, dates, amounts) that do not exist in the Scenario?
- **Information Leakage**: Did the User provide unrequested information too early (e.g., giving the full address before being asked)?
- **Verbatim Copying**: Did the User copy the scenario instructions word-for-word instead of speaking naturally?
- **Logic/Goal Error**: Did the User say the goal was finished (###STOP###) when it wasn't, or refuse to give info that *was* in the scenario?

### Output Format
Output ONLY a JSON object with the following structure. Do not output any markdown or conversational filler.

{{
  "has_error": true,
  "error_type": "Hallucination",
  "reason": "User invented an order ID '12345' not in scenario.",
  "problematic_turn_index": 3
}}
"""
    
    
if __name__ == "__main__":
    # 1. Load Tasks
    # -------------------------------------------------
    
    domain = "retail"
    tasks = load_tasks(domain, "base")
    print(f"Loaded {len(tasks)} tasks.")
    task_map = {t.id: t for t in tasks}

    user_sizes = ["3b", "7b"]
    analysis_inputs = []
    
    for size in user_sizes:
        results_file = f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/simulations/Base-{domain}-trial_5_llm_agent_qwen-2.5-72b_user_simulator_qwen-2.5-{size}_temperature0.8.json"
        result = Results.load(Path(results_file))
        result_df = result.to_df()
        
        result_df["success"] = result_df.reward.apply(is_successful) 

        # 3. Filter Failures & Sample
        # -------------------------------------------------
        # 筛选出失败的案例 (User Simulator 出错最容易导致任务失败，重点分析这些)
        failed_df = result_df[result_df["success"] == False]
        print(f"Total failed tasks: {len(failed_df)}")

        # 随机采样 100 个，如果不足 100 个则全选
        sample_size = min(100, len(failed_df))
        sampled_df = failed_df.sample(n=sample_size, random_state=42)
        
        for idx, row in sampled_df.iterrows():
            task_id = row['task_id']
            print(f"Processing the -{idx} sample, Task ID: {task_id}")

            if task_id in task_map:
                user_scenario = task_map[task_id].user_scenario
            else:
                print(f"Warning: Task ID {task_id} not found in tasks.")
                continue

            simulation = result.simulations[idx] 
            text_history = "\n".join(reformulate_messages(simulation.messages))

            full_prompt = PROMPT_TEMPLATE.format(
                user_scenario=str(user_scenario),
                conversation_history=text_history
            )
            
            analysis_inputs.append({"input": full_prompt, "task_id": str(task_id), "user_scenario": str(user_scenario), "conversation_history": text_history})

    output_path = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/data/user_simulator_error_analysis/{domain}/test.jsonl"
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    dump_json(analysis_inputs, output_path, line_by_line=True)
    
    print(f"Saved {len(analysis_inputs)} analysis prompts to {output_path}")
    if len(analysis_inputs) > 0:
        print("\n--- Example Input ---")
        print(analysis_inputs[0]["input"] + "...")
    
    