import os
import pandas as pd
import numpy as np
from sklearn.metrics import (
    cohen_kappa_score, 
    accuracy_score, 
    f1_score, 
    precision_score, 
    recall_score, 
    matthews_corrcoef
)


# --- 配置区域 ---

# 1. 基础路径配置
BASE_RESULT_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v2"
GPT_DETAILS_DIR = f"{BASE_RESULT_DIR}/GPT4.1/details"
OUTPUT_DIR = f"{BASE_RESULT_DIR}/alignment_report"

# 2. 待测模型列表
CANDIDATE_LIST = [
    "Qwen2.5-72B-Instruct",
    "Qwen3-30B-A3B-Instruct-2507",
    "Qwen3-30B-A3B-Thinking-2507",
    "Qwen3-235B-A22B-Instruct-2507"
]

# 3. 实验配置
USER_SIMULATOR_PREFIX = "prompt_stack_user_simulator_v2"
DOMAIN = "retail"
SIZES = ["3b", "7b", "14b", "32b", "72b"]

# 4. 需要纳入计算的所有 Key
SUB_KEYS = [
    "1_1_Hallucination", "1_2_State_Confusion", "1_3_Ungrounded_Confirmation",
    "2_1_Constraint_Violation", "2_2_Conditional_Logic_Failure",
    "3_1_Goal_Misunderstanding", "3_2_Omission_Premature_Termination", 
    "3_3_Stagnation", "3_4_Goal_Completeness_Check", "3_5_Cooperativeness",
    "4_1_Protocol_Failure", "4_2_Mixed_Generation"
]
MAIN_KEYS = [
    "1_Faithfulness_Consistency", "2_Policy_Adherence", 
    "3_Goal_Completion_Progression", "4_Format_Protocol"
]
# 这里将所有维度合并考虑
ALL_KEYS = MAIN_KEYS + SUB_KEYS

def calculate_global_alignment():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    
    summary_results = []
    
    print(f"Starting Global Alignment Analysis for {len(CANDIDATE_LIST)} candidates...")
    print("=" * 60)

    for candidate_name in CANDIDATE_LIST:
        print(f"Processing: {candidate_name}")
        candidate_details_dir = f"{BASE_RESULT_DIR}/{candidate_name}/details"
        
        # 用于存储该模型下所有Size、所有样本、所有维度的扁平化数据
        global_y_true = [] # GPT
        global_y_pred = [] # Candidate
        
        total_samples_count = 0 # 统计处理了多少个“样本行”
        
        for size in SIZES:
            filename = f"{USER_SIMULATOR_PREFIX}_{size}_{DOMAIN}_details.xlsx"
            gpt_path = os.path.join(GPT_DETAILS_DIR, filename)
            cand_path = os.path.join(candidate_details_dir, filename)
            
            # 1. 文件检查
            if not os.path.exists(gpt_path) or not os.path.exists(cand_path):
                # print(f"  - Warning: Missing files for size {size}, skipping.")
                continue
                
            # 2. 读取数据
            try:
                df_gpt = pd.read_excel(gpt_path)
                df_cand = pd.read_excel(cand_path)
            except Exception as e:
                print(f"  - Error reading files for size {size}: {e}")
                continue
                
            # 3. 索引对齐
            df_gpt['Index'] = df_gpt['Index'].astype(str)
            df_cand['Index'] = df_cand['Index'].astype(str)
            df_gpt.set_index('Index', inplace=True)
            df_cand.set_index('Index', inplace=True)
            
            common_indices = df_gpt.index.intersection(df_cand.index)
            if len(common_indices) == 0:
                continue
                
            df_gpt = df_gpt.loc[common_indices]
            df_cand = df_cand.loc[common_indices]
            
            # 4. 提取公共列
            valid_keys = [k for k in ALL_KEYS if k in df_gpt.columns and k in df_cand.columns]
            
            # 5. 合并并处理 NaN
            # suffix: _gpt, _cand
            df_gpt_sub = df_gpt[valid_keys].add_suffix('_gpt')
            df_cand_sub = df_cand[valid_keys].add_suffix('_cand')
            
            combined = pd.concat([df_gpt_sub, df_cand_sub], axis=1)
            
            # 只要某一行在任意列包含NaN，就丢弃这一整行样本
            # (严格模式：确保对比是基于完全相同的信息集)
            combined_clean = combined.dropna()
            
            if len(combined_clean) == 0:
                continue
                
            total_samples_count += len(combined_clean)
            
            # 6. 数据扁平化 (Flattening)
            # 将 N行 * D列 的矩阵拉直成 1维数组
            # 这样做的物理含义是：每一个(样本, 维度)的判断都作为一个独立的观测点
            
            # 提取 GPT 的所有数据点
            cols_gpt = [f"{k}_gpt" for k in valid_keys]
            vals_gpt = combined_clean[cols_gpt].values.flatten()
            
            # 提取 Candidate 的所有数据点
            cols_cand = [f"{k}_cand" for k in valid_keys]
            vals_cand = combined_clean[cols_cand].values.flatten()
            
            global_y_true.extend(vals_gpt)
            global_y_pred.extend(vals_cand)
            
        # --- 计算该 Candidate 的全局指标 ---
        if len(global_y_true) > 0:
            # 确保转为 int
            y_true = np.array(global_y_true).astype(int)
            y_pred = np.array(global_y_pred).astype(int)
            
            kappa = cohen_kappa_score(y_true, y_pred)
            acc = accuracy_score(y_true, y_pred)
            mcc = matthews_corrcoef(y_true, y_pred)
            
            # 2. 分类性能 (将 GPT-4 视为 Ground Truth)
            # zero_division=0 防止分母为0报错
            f1 = f1_score(y_true, y_pred, zero_division=0)
            precision = precision_score(y_true, y_pred, zero_division=0)
            recall = recall_score(y_true, y_pred, zero_division=0)
            
            # 计算严格度偏好 (Pass Rate)
            # 全局来看，该模型打1分的概率 vs GPT打1分的概率
            pass_rate_gpt = np.mean(y_true)
            pass_rate_cand = np.mean(y_pred)
            bias = pass_rate_cand - pass_rate_gpt # 正值表示更宽容，负值表示更严格
            
            summary_results.append({
                "Model_Name": candidate_name,
                "Global_Cohen_Kappa": kappa,
                "Global_MCC": mcc,           # 新增：马修斯相关系数
                "Global_F1_Score": f1,       # 新增：F1
                "Global_Accuracy": acc,
                "Precision": precision,      # 新增：查准率 (衡量是否太松)
                "Recall": recall,            # 新增：查全率 (衡量是否太严)
                "Bias (Cand - GPT)": bias,
                "Total_Valid_Samples": total_samples_count,
                "Total_Data_Points": len(y_true) # Samples * Dimensions
            })
            print(f"  -> Done. Kappa: {kappa:.4f}, Points: {len(y_true)}")
        else:
            print(f"  -> No valid data found.")
            summary_results.append({
                "Model_Name": candidate_name,
                "Global_Cohen_Kappa": "N/A"
            })

    # --- 保存最终汇总结果 ---
    if summary_results:
        df_summary = pd.DataFrame(summary_results)
        
        # 按 Kappa 降序排列
        # 注意处理 'N/A' 的情况
        df_sorted = df_summary[df_summary["Global_Cohen_Kappa"] != "N/A"].sort_values(
            by="Global_Cohen_Kappa", ascending=False
        )
        
        output_file = f"{OUTPUT_DIR}/Global_Alignment_Leaderboard.xlsx"
        df_sorted.to_excel(output_file, index=False)
        
        print("=" * 60)
        print("Final Leaderboard:")
        # 调整打印列，展示更多信息
        display_cols = ["Model_Name", "Global_Cohen_Kappa", "Global_MCC", "Global_F1_Score", "Precision", "Recall"]
        print(df_sorted[display_cols].to_markdown(index=False))
        print(f"\nResults saved to {output_file}")
    
if __name__ == "__main__":
    calculate_global_alignment()