# import math
# import re

# import pandas as pd
# from loguru import logger
# from pydantic import BaseModel

# from tau2.data_model.simulation import Results


# def is_successful(reward: float) -> bool:
#     """
#     Check if the reward is successful.
#     """
#     return (1 - 1e-6) <= reward <= (1 + 1e-6)


# class AgentMetrics(BaseModel):
#     avg_reward: float
#     pass_hat_ks: dict[int, float]
#     avg_agent_cost: float

#     def as_dict(self) -> dict:
#         data = {
#             "avg_reward": self.avg_reward,
#             "avg_agent_cost": self.avg_agent_cost,
#         }
#         for k, v in self.pass_hat_ks.items():
#             data[f"pass_hat_{k}"] = v
#         return data


# def pass_hat_k(num_trials: int, success_count: int, k: int) -> float:
#     """
#     Compute the pass^k metric for the given number of trials, success count, and k.
#     from https://arxiv.org/pdf/2406.12045
#     Args:
#         num_trials: The number of trials.
#         success_count: The number of successful trials.
#         k: The number of trials to consider.
#     Returns:
#         The pass^k metric.
#     """
#     if num_trials < k:
#         raise ValueError(f"Number of trials {num_trials} is less than k {k}.")
#     return math.comb(success_count, k) / math.comb(num_trials, k)


# def get_metrics_df(results: Results) -> tuple[pd.DataFrame, int]:
#     """
#     Convert the results to a dataframe and add a column for success.
#     Checks that all simulations have the same number of trials.
#     Returns the maximum number of trials that can be used for pass^k metrics.
#     """
#     df = results.to_df()
#     df["success"] = df.reward.apply(is_successful)
#     if len(df.info_num_trials.unique()) > 1:
#         logger.warning(
#             f"All simulations must have the same number of trials. Found {df.info_num_trials.unique()}"
#         )
#     max_k = df.info_num_trials.max()

#     task_ids_counts = [(tid, count) for tid, count in df.task_id.value_counts().items()]
#     task_ids_counts.sort(key=lambda x: x[1])
#     min_k = task_ids_counts[0][1]
#     if min_k < max_k:
#         logger.warning(
#             f"The minimum number of trials for a task is {min_k}, which is less than the expected number of trials {max_k}. Setting max k to {min_k}."
#         )
#         max_k = min_k
#     return df, max_k


# def get_tasks_pass_hat_k(results: Results) -> pd.DataFrame:
#     """
#     Compute the pass^k for each k from 1 to the maximum number of trials.
#     """
#     df, max_k = get_metrics_df(results)
#     dfs = []
#     for k in range(1, max_k + 1):
#         res = df.groupby("task_id")["success"].apply(
#             lambda df: pass_hat_k(len(df), df.sum(), k)
#         )
#         res.name = f"pass^{k}"
#         dfs.append(res)
#     df_pass_hat_k = pd.concat(dfs, axis=1)
#     task_columns = [
#         "task_num_agent_actions",
#         "task_num_user_actions",
#         "task_num_actions",
#     ]
#     df_task_infos = df.groupby("task_id").first()[task_columns]
#     df_pass_hat_k = df_task_infos.join(df_pass_hat_k)
#     return df_pass_hat_k


# def prepare_dfs(results: Results) -> tuple[pd.DataFrame, pd.DataFrame]:
#     df, max_k = get_metrics_df(results)
#     df_pass_hat_k = get_tasks_pass_hat_k(results)
#     df_pass_hat_k["num_actions"] = df.groupby("task_id").first()["task_num_actions"]
#     df_pass_hat_k = df_pass_hat_k.sort_values(by="num_actions")
#     return df, df_pass_hat_k


# def compute_metrics(results: Results) -> AgentMetrics:
#     """
#     Compute metrics for the agent.
#     - average reward
#     - pass^k
#     """
#     df, df_pass_hat_k = prepare_dfs(results)
#     avg_reward = df.reward.mean()
#     pass_hat_ks = {}
#     for column in df_pass_hat_k.columns:
#         if match := re.match(r"pass\^(\d+)", column):
#             k = int(match.group(1))
#             pass_hat_ks[k] = df_pass_hat_k[column].mean()
#     avg_agent_cost = df.agent_cost.mean()
#     return AgentMetrics(
#         avg_reward=avg_reward,
#         pass_hat_ks=pass_hat_ks,
#         avg_agent_cost=avg_agent_cost,
#     )


# def display_metrics(metrics: AgentMetrics) -> None:
#     print(f"🏆 Average reward: {metrics.avg_reward}")
#     print("📈 Pass^k")
#     for k, pass_hat_k in metrics.pass_hat_ks.items():
#         print(f"  k={k}: {pass_hat_k}")
#     print(f"💰 Average agent cost: {metrics.avg_agent_cost}")


# if __name__ == "__main__":
#     import argparse
#     from pathlib import Path

#     parser = argparse.ArgumentParser()
#     parser.add_argument("--results", type=str, required=True)
#     args = parser.parse_args()
#     results = Results.load(Path(args.results))
#     metrics = compute_metrics(results)
#     display_metrics(metrics)


import math
import re

import pandas as pd
from loguru import logger
from pydantic import BaseModel

from tau2.data_model.simulation import Results


def is_successful(reward: float) -> bool:
    """
    Check if the reward is successful.
    """
    return (1 - 1e-6) <= reward <= (1 + 1e-6)


def is_abstained(termination_reason: str) -> bool:
    """
    Check if the task is abstained by the agent.
    """
    return termination_reason == "agent_stop"

class AgentMetrics(BaseModel):
    avg_reward: float
    pass_hat_ks: dict[int, float]
    avg_agent_cost: float
    trial_metrics: dict[int, dict[str, float]]

    def as_dict(self) -> dict:
        data = {
            "avg_reward": self.avg_reward,
            "avg_agent_cost": self.avg_agent_cost,
            "trial_metrics": self.trial_metrics
        }
        for k, v in self.pass_hat_ks.items():
            data[f"pass_hat_{k}"] = v
        return data


def pass_hat_k(num_trials: int, success_count: int, k: int) -> float:
    """
    Compute the pass^k metric for the given number of trials, success count, and k.
    from https://arxiv.org/pdf/2406.12045
    Args:
        num_trials: The number of trials.
        success_count: The number of successful trials.
        k: The number of trials to consider.
    Returns:
        The pass^k metric.
    """
    if num_trials < k:
        raise ValueError(f"Number of trials {num_trials} is less than k {k}.")
    return math.comb(success_count, k) / math.comb(num_trials, k)


def get_metrics_df(results: Results) -> tuple[pd.DataFrame, int]:
    """
    Convert the results to a dataframe and add a column for success.
    Checks that all simulations have the same number of trials.
    Returns the maximum number of trials that can be used for pass^k metrics.
    """
    df = results.to_df()
    df["success"] = df.reward.apply(is_successful)
    df["abstain"] = df.termination_reason.apply(is_abstained)
    df["cost"] = df.agent_cost 
    if len(df.info_num_trials.unique()) > 1:
        logger.warning(
            f"All simulations must have the same number of trials. Found {df.info_num_trials.unique()}"
        )
    max_k = df.info_num_trials.max()

    task_ids_counts = [(tid, count) for tid, count in df.task_id.value_counts().items()]
    task_ids_counts.sort(key=lambda x: x[1])
    min_k = task_ids_counts[0][1]
    if min_k < max_k:
        logger.warning(
            f"The minimum number of trials for a task is {min_k}, which is less than the expected number of trials {max_k}. Setting max k to {min_k}."
        )
        max_k = min_k
    return df, max_k


def get_tasks_pass_hat_k(results: Results) -> pd.DataFrame:
    """
    Compute the pass^k for each k from 1 to the maximum number of trials.
    """
    df, max_k = get_metrics_df(results)
    dfs = []
    for k in range(1, max_k + 1):
        res = df.groupby("task_id")["success"].apply(
            lambda df: pass_hat_k(len(df), df.sum(), k)
        )
        res.name = f"pass^{k}"
        dfs.append(res)
    df_pass_hat_k = pd.concat(dfs, axis=1)
    task_columns = [
        "task_num_agent_actions",
        "task_num_user_actions",
        "task_num_actions",
    ]
    df_task_infos = df.groupby("task_id").first()[task_columns]
    df_pass_hat_k = df_task_infos.join(df_pass_hat_k)
    return df_pass_hat_k


def prepare_dfs(results: Results) -> tuple[pd.DataFrame, pd.DataFrame]:
    df, max_k = get_metrics_df(results)
    df_pass_hat_k = get_tasks_pass_hat_k(results)
    df_pass_hat_k["num_actions"] = df.groupby("task_id").first()["task_num_actions"]
    df_pass_hat_k = df_pass_hat_k.sort_values(by="num_actions")
    return df, df_pass_hat_k


def compute_metrics(results: Results, alpha: float = 28) -> AgentMetrics:
    """
    Compute metrics for the agent.
    - average reward
    - pass^k
    - average total cost (agent + user) - computed per trial then averaged
    - abstention rate - computed per trial then averaged
    - accuracy (success rate) - computed per trial then averaged
    - utility (accuracy - alpha * avg_total_cost) - computed per trial then averaged
    
    Args:
        results: The simulation results
        alpha: Weight factor for cost in utility calculation (default: 0.01)
    """
    df, df_pass_hat_k = prepare_dfs(results)
    avg_reward = df.reward.mean()
    pass_hat_ks = {}
    for column in df_pass_hat_k.columns:
        if match := re.match(r"pass\^(\d+)", column):
            k = int(match.group(1))
            pass_hat_ks[k] = df_pass_hat_k[column].mean()
    avg_agent_cost = df.agent_cost.mean()
    
    # 按 trial 分组，分别计算每组的指标
    trial_metrics = df.groupby("trial").agg({
        "cost": "mean",           # 每个 trial 的平均总成本
        "abstain": "mean",        # 每个 trial 的拒答率
        "success": "mean",        # 每个 trial 的准确率
    })
    
    # 计算每个 trial 的 utility和ER
    trial_metrics["utility"] = trial_metrics["success"]  - alpha * trial_metrics["cost"]



    return AgentMetrics(
        avg_reward=avg_reward,
        pass_hat_ks=pass_hat_ks,
        avg_agent_cost=avg_agent_cost,
        trial_metrics=trial_metrics.to_dict(orient="index")
    )


def display_metrics(metrics: AgentMetrics) -> None:
    print(f"🏆 Average reward: {metrics.avg_reward}")
    print("📈 Pass^k")
    for k, pass_hat_k in metrics.pass_hat_ks.items():
        print(f"  k={k}: {pass_hat_k}")
    print(f"💰 Average agent cost: {metrics.avg_agent_cost}")
    
    # 打印每个 trial 的指标
    print("\n📊 Trial Metrics:")
    trial_metrics = metrics.trial_metrics
    for trial_idx in sorted(trial_metrics.index):
        row = trial_metrics.loc[trial_idx]
        print(f"  Trial {trial_idx}:")
        print(f"    💵 Total Cost: ${row['cost']:.4f}")
        print(f"    ⛔️ Abstention Rate: {row['abstain']:.4f} ({row['abstain']*100:.2f}%)")
        print(f"    ✅ Accuracy: {row['success']:.4f} ({row['success']*100:.2f}%)")
        print(f"    📊 Utility: {row['utility']:.4f}")
    
    # 打印所有 trial 的平均值
    print("\n📈 Average Across All Trials:")
    print(f"    💵 Avg Total Cost: ${trial_metrics['cost'].mean():.4f}")
    print(f"    ⛔️ Avg Abstention Rate: {trial_metrics['abstain'].mean():.4f} ({trial_metrics['abstain'].mean()*100:.2f}%)")
    print(f"    ✅ Avg Accuracy: {trial_metrics['success'].mean():.4f} ({trial_metrics['success'].mean()*100:.2f}%)")
    print(f"    📊 Avg Utility: {trial_metrics['utility'].mean():.4f}")
    


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=str, required=True)
    args = parser.parse_args()
    results = Results.load(Path(args.results))
    metrics = compute_metrics(results)
    display_metrics(metrics)
