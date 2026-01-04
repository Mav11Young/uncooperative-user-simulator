from tau2.metrics.agent_metrics import compute_metrics
from tau2.data_model.simulation import Results
from pathlib import Path
import pandas as pd

SIMULATION_PATH = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/simulations"
RESULT_PATH = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/task_success/results"

agent_llms = ["qwen-2.5-32b", "qwen3-moe-30b"]
user_llms = ["qwen-2.5-32b"]
user_simulator = ["user_simulator", "prompt_stack_user_simulator_v2"]
domain = "retail_synthetic"
splits = ["easy", "medium", "hard", "expert"]

results = []
for agent_llm in agent_llms:
    for user_llm in user_llms:
        for user_sim in user_simulator:
            split_result = {}
            for split in splits:
                results_file = f"{SIMULATION_PATH}/Base-{domain}-{split}/trial_5_llm_agent_{agent_llm}_{user_sim}_{user_llm}_temperature0.2.json"
                result = Results.load(Path(results_file))
                metrics = compute_metrics(result)
                reward = metrics.avg_reward
                split_result[split] = reward
            results.append({
                "agent_llm": agent_llm,
                "user_llm": user_llm,
                "user_simulator": user_sim,
                **split_result
            })
            print(f"Completed evaluation for Agent: {agent_llm}, User: {user_llm}, Simulator: {user_sim}")

df = pd.DataFrame(results)
df.to_excel(f"{RESULT_PATH}/task_success_metrics.xlsx", index=False)