import os
import sys
import pandas as pd
import numpy as np
from sklearn.metrics import cohen_kappa_score, accuracy_score

# --- 配置区域 ---

# 1. 基准模型（GPT-4.1）的详细数据路径 (Gold Standard)
# 也就是上一段代码生成的 details 目录
GPT_DETAILS_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v2/GPT4.1/details"

# 2. 待测模型（本地模型）的详细数据路径 (Candidate Evaluator)
# 修改为你当前需要评估的本地模型路径
CANDIDATE_NAME = "Qwen2.5-72B-Instruct" 
CANDIDATE_NAME = "Qwen3-30B-A3B-Instruct-2507"
CANDIDATE_NAME = "Qwen3-30B-A3B-Thinking-2507"
CANDIDATE_NAME = "Qwen3-235B-A22B-Instruct-2507"
CANDIDATE_DETAILS_DIR = f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v2/{CANDIDATE_NAME}/details"

# 3. 结果保存路径
ALIGNMENT_RESULT_DIR = f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v2/alignment_report"

# 4. 其他配置
USER_SIMULATOR_PREFIX = "prompt_stack_user_simulator_v2" # 文件名前缀
DOMAIN = "retail"
SIZES = ["3b", "7b", "14b", "32b", "72b"]

# 定义需要计算的 Keys
SUB_KEYS = [
    "1_1_Hallucination", "1_2_State_Confusion", "1_3_Ungrounded_Confirmation",
    "2_1_Constraint_Violation", "2_2_Conditional_Logic_Failure",
    "3_1_Goal_Misunderstanding", "3_2_Omission_Premature_Termination", 
    "3_3_Stagnation", "3_4_Goal_Completeness_Check", "3_5_Cooperativeness",
    "4_1_Protocol_Failure", "4_2_Mixed_Generation"
]

# 也可以顺便计算 Main Keys，虽然它们是衍生的
MAIN_KEYS = [
    "1_Faithfulness_Consistency", "2_Policy_Adherence", 
    "3_Goal_Completion_Progression", "4_Format_Protocol"
]

ALL_KEYS = MAIN_KEYS + SUB_KEYS

def calculate_alignment():
    os.makedirs(ALIGNMENT_RESULT_DIR, exist_ok=True)
    
    # 用于存储所有文件合并后的数据
    # key: metric_name, value: {'y_true': [], 'y_pred': []}
    aggregated_data = {key: {'y_true': [], 'y_pred': []} for key in ALL_KEYS}
    
    total_samples_processed = 0
    total_samples_dropped = 0

    print(f"Start Alignment Analysis: {CANDIDATE_NAME} vs GPT4.1")
    print("-" * 50)

    for size in SIZES:
        # 构建文件名
        filename = f"{USER_SIMULATOR_PREFIX}_{size}_{DOMAIN}_details.xlsx"
        gpt_path = os.path.join(GPT_DETAILS_DIR, filename)
        candidate_path = os.path.join(CANDIDATE_DETAILS_DIR, filename)

        # 检查文件是否存在
        if not os.path.exists(gpt_path) or not os.path.exists(candidate_path):
            print(f"Skipping size {size}: File not found.")
            continue

        # 读取数据
        try:
            df_gpt = pd.read_excel(gpt_path)
            df_candidate = pd.read_excel(candidate_path)
        except Exception as e:
            print(f"Error reading files for size {size}: {e}")
            continue

        # 确保 Index 是字符串类型，防止一个是int一个是str导致匹配失败
        df_gpt['Index'] = df_gpt['Index'].astype(str)
        df_candidate['Index'] = df_candidate['Index'].astype(str)

        # 设置 Index 为索引以便对齐
        df_gpt.set_index('Index', inplace=True)
        df_candidate.set_index('Index', inplace=True)

        # --- 1. 找交集 (Intersection) ---
        common_indices = df_gpt.index.intersection(df_candidate.index)
        
        if len(common_indices) == 0:
            print(f"Warning: No common indices found for size {size}")
            continue

        # 只保留公共部分
        df_gpt_aligned = df_gpt.loc[common_indices]
        df_candidate_aligned = df_candidate.loc[common_indices]

        # --- 2. 提取需要的列 ---
        # 只提取我们关心的评分列
        cols_to_use = [col for col in ALL_KEYS if col in df_gpt_aligned.columns and col in df_candidate_aligned.columns]
        
        df_gpt_subset = df_gpt_aligned[cols_to_use]
        df_candidate_subset = df_candidate_aligned[cols_to_use]

        # --- 3. NaN 处理 (核心逻辑) ---
        # 我们将两个表横向拼接，检查每一行是否有NaN
        combined_temp = df_gpt_subset.join(df_candidate_subset, lsuffix='_gpt', rsuffix='_cand')
        
        # 记录原始数量
        original_count = len(combined_temp)
        
        # 删除任何含有 NaN 的行
        combined_clean = combined_temp.dropna()
        
        # 记录清洗后的数量
        clean_count = len(combined_clean)
        dropped_count = original_count - clean_count
        
        total_samples_processed += clean_count
        total_samples_dropped += dropped_count

        print(f"Size {size}: Processed {clean_count} samples (Dropped {dropped_count} due to NaN)")

        # --- 4. 将清洗后的数据加入聚合列表 ---
        for key in cols_to_use:
            # 提取真值 (GPT) 和 预测值 (Candidate)
            # 注意 join 后的列名变化
            y_true = combined_clean[f"{key}_gpt"].values
            y_pred = combined_clean[f"{key}_cand"].values
            
            aggregated_data[key]['y_true'].extend(y_true)
            aggregated_data[key]['y_pred'].extend(y_pred)

    print("-" * 50)
    print(f"Total valid samples across all sizes: {total_samples_processed}")
    print(f"Total dropped samples: {total_samples_dropped}")
    print("-" * 50)

    # --- 5. 计算 Kappa 和 其他指标 ---
    results_list = []

    for key in ALL_KEYS:
        y_true = aggregated_data[key]['y_true']
        y_pred = aggregated_data[key]['y_pred']

        if len(y_true) == 0:
            continue

        # 确保数据是整数类型 (0/1)
        y_true = [int(x) for x in y_true]
        y_pred = [int(x) for x in y_pred]

        # 计算 Cohen's Kappa
        kappa = cohen_kappa_score(y_true, y_pred)
        
        # 计算 Accuracy (作为辅助)
        acc = accuracy_score(y_true, y_pred)
        
        # 计算分布情况 (GPT打1的比例 vs Candidate打1的比例)
        gpt_pos_rate = sum(y_true) / len(y_true)
        cand_pos_rate = sum(y_pred) / len(y_pred)

        results_list.append({
            "Metric": key,
            "Cohen_Kappa": kappa,
            "Accuracy": acc,
            "GPT_Pass_Rate": gpt_pos_rate,
            "Candidate_Pass_Rate": cand_pos_rate,
            "Support": len(y_true),
            "Type": "Main Key" if key in MAIN_KEYS else "Sub Key"
        })

    # --- 6. 保存结果 ---
    if results_list:
        df_results = pd.DataFrame(results_list)
        
        # 按 Kappa 排序 (Sub Key 优先展示)
        df_results.sort_values(by=["Type", "Cohen_Kappa"], ascending=[False, False], inplace=True)
        
        output_file = f"{ALIGNMENT_RESULT_DIR}/{CANDIDATE_NAME}_alignment_metrics.xlsx"
        df_results.to_excel(output_file, index=False)
        
        # 打印简报
        print("\nAlignment Report (Top 10 Metrics by Kappa):")
        print(df_results[["Metric", "Cohen_Kappa", "Accuracy"]].head(10).to_markdown(index=False))
        
        print(f"\nFull alignment report saved to: {output_file}")
    else:
        print("No valid data found to calculate alignment.")

if __name__ == "__main__":
    calculate_alignment()