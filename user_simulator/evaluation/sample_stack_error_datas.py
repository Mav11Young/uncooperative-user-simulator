import pandas as pd

def find_improved_indices(file1_path, file2_path):
    try:
        # 读取两个Excel文件
        df1 = pd.read_excel(file1_path)
        df2 = pd.read_excel(file2_path)
        
        # 检查必要的列是否存在
        required_columns = ['Index', '3_Goal_Completion_Progression']
        for col in required_columns:
            if col not in df1.columns or col not in df2.columns:
                print(f"错误: 确保两个文件中都包含列: {col}")
                return

        # 合并两个DataFrame，依据 'Index' 列进行对齐
        # suffixes参数用于区分两个文件中同名的列，分别加上 _first 和 _second 后缀
        merged_df = pd.merge(df1, df2, on='Index', suffixes=('_first', '_second'))
        
        # 筛选条件：
        # 1. first.xlsx 中该列值为 0
        # 2. second.xlsx 中该列值为 1 (代表正确)
        condition = (merged_df['3_Goal_Completion_Progression_first'] == 0) & \
                    (merged_df['3_Goal_Completion_Progression_second'] == 1)
        
        # 提取符合条件的 Index
        result_indices = merged_df.loc[condition, 'Index'].tolist()
        
        return result_indices

    except FileNotFoundError:
        print("错误: 未找到文件，请检查文件名和路径。")
    except Exception as e:
        print(f"发生错误: {e}")

# 使用示例
if __name__ == "__main__":
    # 请确保文件名与你的实际文件名一致
    first_file = '/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v2/GPT4.1/details/prompt_stack_user_simulator_v2_32b_retail_details.xlsx'
    second_file = '/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v2/GPT4.1/details/user_simulator_32b_retail_details.xlsx'
    
    indices = find_improved_indices(first_file, second_file)
    
    if indices is not None:
        print(f"在 {first_file} 中为0，但在 {second_file} 中变正确的 Index 共有 {len(indices)} 个:")
        print(indices)