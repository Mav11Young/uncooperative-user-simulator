import pandas as pd
import sys
import os
from pathlib import Path

# 添加项目路径
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")

# Raw score文件的基础目录
RAW_SCORE_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/task_success/results/raw"


def get_raw_score_file_path(eval_file_path: str) -> str:
    """
    从evaluation文件路径中提取文件名，找到对应的raw score file路径
    
    Args:
        eval_file_path: evaluation结果文件路径
        
    Returns:
        raw score文件路径
    """
    # 提取文件名（不包含路径）
    file_name = os.path.basename(eval_file_path)
    # 构建raw score文件路径
    raw_score_path = os.path.join(RAW_SCORE_BASE_DIR, "Base-retail", file_name)
    return raw_score_path


def load_reward_mapping(raw_score_file: str) -> dict:
    """
    从raw score文件中加载Reward映射
    
    Args:
        raw_score_file: raw score文件路径
        
    Returns:
        {(Task ID, Trial): Reward}的字典映射
    """
    if not os.path.exists(raw_score_file):
        raise FileNotFoundError(f"Raw score file not found: {raw_score_file}")
    
    df = pd.read_excel(raw_score_file)
    
    # 检查必要的列
    if "Task ID" not in df.columns or "Trial" not in df.columns or "Reward" not in df.columns:
        raise ValueError(f"Raw score file missing required columns: {df.columns.tolist()}")
    
    # 建立映射：{(Task ID, Trial): Reward}
    reward_map = {}
    for _, row in df.iterrows():
        task_id = row["Task ID"]
        trial = row["Trial"]
        reward = row["Reward"]
        # None或NaN视为错误（0）
        if pd.isna(reward):
            reward = 0
        else:
            reward = int(reward)
        reward_map[(task_id, trial)] = reward
    
    return reward_map


def find_diff_cases(
    source_file: str, 
    target_file: str, 
    source_reward_required: bool = None,
    target_reward_required: bool = None
):
    """
    找到source中四个大项都不存在错误，但是target中存在错误的case
    同时支持检查Reward：可灵活指定source和target的correctness要求
    
    Args:
        source_file: source评分结果文件路径
        target_file: target评分结果文件路径
        source_reward_required: source的Reward要求，True表示必须correct(1)，False表示必须incorrect(0)，None表示不检查
        target_reward_required: target的Reward要求，True表示必须correct(1)，False表示必须incorrect(0)，None表示不检查
    """
    # 读取Excel文件
    df_source = pd.read_excel(source_file)
    df_target = pd.read_excel(target_file)
    
    # 判断是否需要检查Reward
    check_reward = source_reward_required is not None or target_reward_required is not None
    
    # 加载Reward映射（如果需要检查Reward）
    source_reward_map = {}
    target_reward_map = {}
    if check_reward:
        try:
            source_raw_score_file = get_raw_score_file_path(source_file)
            target_raw_score_file = get_raw_score_file_path(target_file)
            source_reward_map = load_reward_mapping(source_raw_score_file)
            target_reward_map = load_reward_mapping(target_raw_score_file)
            print(f"Loaded reward mappings from:")
            print(f"  Source: {source_raw_score_file}")
            print(f"  Target: {target_raw_score_file}")
        except Exception as e:
            print(f"Warning: Failed to load reward mappings: {e}")
            print("Continuing without reward check...")
            check_reward = False
    
    # 四个主键
    main_keys = [
        "1_Faithfulness_Consistency",
        "2_Policy_Adherence",
        "3_Goal_Completion_Progression",
        "4_Format_Protocol"
    ]
    
    # 检查必要的列是否存在
    required_cols = ["Task ID", "Trial"] + main_keys
    for col in required_cols:
        if col not in df_source.columns:
            raise ValueError(f"Source file missing required column: {col}")
        if col not in df_target.columns:
            raise ValueError(f"Target file missing required column: {col}")
    
    # 判断source中每个样本的四个主键是否都不存在错误（都是1）
    def source_no_error(row):
        """判断source中该行是否四个主键都是1（无错误）"""
        for key in main_keys:
            value = row[key]
            # 处理NaN值，NaN视为有错误
            if pd.isna(value) or value != 1:
                return False
        return True
    
    # 判断target中每个样本是否存在错误（至少有一个主键是0）
    def target_has_error(row):
        """判断target中该行是否至少有一个主键是0（有错误）"""
        for key in main_keys:
            value = row[key]
            # 处理NaN值，NaN视为有错误
            if pd.isna(value) or value == 0:
                return True
        return False
    
    # 为source和target添加标记列
    df_source["source_no_error"] = df_source.apply(source_no_error, axis=1)
    df_target["target_has_error"] = df_target.apply(target_has_error, axis=1)
    
    # 找到满足条件的Index
    # 条件：source中四个大项都不存在错误（都是1），且target中存在错误（至少有一个是0）
    # 只需要存在一个trial组合满足上述条件就视作符合条件
    
    # 使用字典记录每个Task ID对应的符合条件的Trial列表
    result_dict = {}  # {Task ID: [Trial1, Trial2, ...]}
    
    # 获取所有唯一的Index
    all_indices = set(df_source["Task ID"].unique()) | set(df_target["Task ID"].unique())
    
    for index in sorted(all_indices):
        source_rows = df_source[df_source["Task ID"] == index]
        target_rows = df_target[df_target["Task ID"] == index]
        
        if source_rows.empty or target_rows.empty:
            continue
        
        # 记录符合条件的trial列表
        matching_trials = []
        
        # 如果有Trial列，按Trial匹配
        if "Trial" in df_source.columns and "Trial" in df_target.columns:
            # 获取source和target中共同的Trial值
            source_trials = set(source_rows["Trial"].unique())
            target_trials = set(target_rows["Trial"].unique())
            common_trials = source_trials & target_trials
            
            for trial in sorted(common_trials):
                source_trial_row = source_rows[source_rows["Trial"] == trial]
                target_trial_row = target_rows[target_rows["Trial"] == trial]
                
                if not source_trial_row.empty and not target_trial_row.empty:
                    # 检查source中该trial是否无错误（四个主键都是1）
                    source_ok = source_trial_row.iloc[0]["source_no_error"]
                    # 检查target中该trial是否有错误（至少有一个主键是0）
                    target_has_err = target_trial_row.iloc[0]["target_has_error"]
                    
                    # 如果启用Reward检查，还需要检查Reward条件
                    reward_ok = True
                    if check_reward:
                        source_reward = source_reward_map.get((index, trial), 0)  # 默认视为错误
                        target_reward = target_reward_map.get((index, trial), 0)  # 默认视为错误
                        
                        # 检查source的Reward要求
                        source_reward_ok = True
                        if source_reward_required is not None:
                            if source_reward_required:
                                source_reward_ok = (source_reward == 1)  # 必须correct
                            else:
                                source_reward_ok = (source_reward == 0)  # 必须incorrect
                        
                        # 检查target的Reward要求
                        target_reward_ok = True
                        if target_reward_required is not None:
                            if target_reward_required:
                                target_reward_ok = (target_reward == 1)  # 必须correct
                            else:
                                target_reward_ok = (target_reward == 0)  # 必须incorrect
                        
                        reward_ok = source_reward_ok and target_reward_ok
                    
                    if source_ok and target_has_err and reward_ok:
                        matching_trials.append(trial)
        else:
            # 没有Trial列，检查该Index的所有行
            # 只要source中至少有一行无错误，且target中至少有一行有错误，就符合条件
            source_has_ok = source_rows["source_no_error"].any()
            target_has_err = target_rows["target_has_error"].any()
            
            # 如果启用Reward检查，但没有Trial列，检查该Task ID是否存在至少一个trial满足条件
            reward_ok = True
            matching_trials_set = set()
            if check_reward:
                # 根据source_reward_required筛选source的trial
                source_trials_set = set()
                if source_reward_required is not None:
                    if source_reward_required:
                        source_trials_set = {trial for (tid, trial), reward in source_reward_map.items() 
                                            if tid == index and reward == 1}
                    else:
                        source_trials_set = {trial for (tid, trial), reward in source_reward_map.items() 
                                            if tid == index and reward == 0}
                else:
                    # 如果不检查source，则包含所有trial
                    source_trials_set = {trial for (tid, trial) in source_reward_map.keys() if tid == index}
                
                # 根据target_reward_required筛选target的trial
                target_trials_set = set()
                if target_reward_required is not None:
                    if target_reward_required:
                        target_trials_set = {trial for (tid, trial), reward in target_reward_map.items() 
                                            if tid == index and reward == 1}
                    else:
                        target_trials_set = {trial for (tid, trial), reward in target_reward_map.items() 
                                            if tid == index and reward == 0}
                else:
                    # 如果不检查target，则包含所有trial
                    target_trials_set = {trial for (tid, trial) in target_reward_map.keys() if tid == index}
                
                # 记录同时满足source和target要求的trial
                matching_trials_set = source_trials_set & target_trials_set
                reward_ok = len(matching_trials_set) > 0
            
            if source_has_ok and target_has_err and reward_ok:
                # 如果没有Trial列，无法确定具体trial，记录为None
                if matching_trials_set:
                    matching_trials = sorted(matching_trials_set)
                else:
                    matching_trials = [None]  # 表示符合条件但无法确定具体trial
        
        # 如果有符合条件的trial，记录到结果字典中
        if matching_trials:
            result_dict[index] = matching_trials
    
    # 打印结果
    reward_info_parts = []
    if source_reward_required is not None:
        reward_info_parts.append(f"source={'correct' if source_reward_required else 'incorrect'}")
    if target_reward_required is not None:
        reward_info_parts.append(f"target={'correct' if target_reward_required else 'incorrect'}")
    reward_info = f"（包含Reward检查：{', '.join(reward_info_parts)}）" if reward_info_parts else ""
    print(f"找到 {len(result_dict)} 个符合条件的case{reward_info}:")
    for index in sorted(result_dict.keys()):
        trials = result_dict[index]
        if len(trials) == 1:
            if trials[0] is not None:
                print(f"  Task ID: {index}, Trial: {trials[0]}")
            else:
                print(f"  Task ID: {index}, Trial: N/A (no Trial column)")
        else:
            trials_str = ", ".join(str(t) if t is not None else "N/A" for t in trials)
            print(f"  Task ID: {index}, Trials: [{trials_str}]")
    
    return result_dict


if __name__ == "__main__":
    source_file = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v3/GPT4.1/details/Base-retail/trial_2_llm_agent_qwen3-moe-235b_user_simulator_qwen-2.5-72b_temperature0.2.xlsx"
    target_file = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v3/GPT4.1/details/Base-retail/trial_2_llm_agent_qwen3-moe-235b_prompt_stack_user_simulator_tool_v1_qwen-2.5-72b_temperature0.2.xlsx"
    
    if not os.path.exists(source_file):
        print(f"Error: Source file not found: {source_file}")
        sys.exit(1)
    
    if not os.path.exists(target_file):
        print(f"Error: Target file not found: {target_file}")
        sys.exit(1)
    
    # 示例：source correct, target incorrect
    find_diff_cases(source_file, target_file, source_reward_required=None, target_reward_required=False)
