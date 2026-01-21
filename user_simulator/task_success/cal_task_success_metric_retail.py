from tau2.metrics.agent_metrics import compute_metrics
from tau2.data_model.simulation import Results
from pathlib import Path
import pandas as pd
import os

SIMULATION_PATH = "data/simulations"
RESULT_PATH = "user_simulator/task_success/results"

agent_llms = ["qwen3-moe-235b"]
# user_llms = ["qwen-2.5-14b", "qwen-2.5-72b", "qwen3-moe-30b"]
# user_llms = ["qwen3-4b", "qwen3-8b", "qwen3-14b", "qwen3-32b"]
user_llms = ["qwen-2.5-7b", "qwen-2.5-14b", "qwen-2.5-32b", "qwen-2.5-72b", "qwen3-moe-30b", "qwen3-moe-235b"]
# user_llms = ["qwen-2.5-3b", "qwen-2.5-7b", "qwen-2.5-14b", "qwen-2.5-32b", "qwen-2.5-72b", "qwen3-moe-30b", "qwen3-moe-235b", "qwen3-4b", "qwen3-8b", "qwen3-14b", "qwen3-32b"]
user_simulator = ["user_simulator", "prompt_stack_user_simulator_v3", "prompt_stack_user_simulator_tool_v0", "prompt_stack_user_simulator_tool_v1"]
user_simulator = ["user_simulator", "prompt_stack_user_simulator_v3", "prompt_stack_user_simulator_tool_v0", "prompt_stack_user_simulator_tool_v1", "prompt_stack_user_simulator_tool_v2"]
user_simulator = ["user_simulator", "prompt_stack_user_simulator_tool_v1", "prompt_stack_user_simulator_tool_v2"]
domain = "retail"
trail  = 2

# 创建raw目录
raw_dir = Path(RESULT_PATH) / "raw"
raw_dir.mkdir(parents=True, exist_ok=True)

results = []
for agent_llm in agent_llms:
    for user_llm in user_llms:
        user_results = {}
        for user_sim in user_simulator:
            results_file = f"{SIMULATION_PATH}/Base-{domain}/trial_{trail}_llm_agent_{agent_llm}_{user_sim}_{user_llm}_temperature0.2.json"
            result = Results.load(Path(results_file))
            metrics = compute_metrics(result)
            reward = metrics.avg_reward
            user_results[user_sim] = reward
            
            # 保存raw score file
            raw_rows = []
            for sim in result.simulations:
                row = {
                    "Task ID": sim.task_id,
                    "Trial": sim.trial,
                    "Reward": sim.reward_info.reward if sim.reward_info else None,
                }
                
                # DB check结果
                if sim.reward_info and sim.reward_info.db_check:
                    db_check = sim.reward_info.db_check
                    row["DB Match"] = db_check.db_match
                    row["DB Reward"] = db_check.db_reward
                else:
                    row["DB Match"] = None
                    row["DB Reward"] = None
                
                # Communication check结果
                if sim.reward_info and sim.reward_info.communicate_checks:
                    comm_checks = sim.reward_info.communicate_checks
                    row["Comm Check Count"] = len(comm_checks)
                    row["Comm Check Success Count"] = sum(1 for check in comm_checks if check.met)
                    row["Comm Check All Met"] = all(check.met for check in comm_checks) if comm_checks else None
                else:
                    row["Comm Check Count"] = None
                    row["Comm Check Success Count"] = None
                    row["Comm Check All Met"] = None
                
                raw_rows.append(row)
            
            # 生成raw score文件名
            results_file_name = results_file.split(SIMULATION_PATH+"/")[-1]
            raw_score_file_name = results_file_name.replace(".json", ".xlsx")
            raw_score_path = raw_dir / raw_score_file_name
            os.makedirs(os.path.dirname(raw_score_path), exist_ok=True)
            # 保存为Excel文件
            raw_df = pd.DataFrame(raw_rows)
            raw_df.to_excel(raw_score_path, index=False)
            print(f"Saved raw score file: {raw_score_path}")
            
        results.append({
            "agent_llm": agent_llm,
            "user_llm": user_llm,
            **user_results
        })
        print(f"Completed evaluation for Agent: {agent_llm}, User: {user_llm}")

df = pd.DataFrame(results)
df.to_excel(f"{RESULT_PATH}/task_success_metrics_retail.xlsx", index=False)