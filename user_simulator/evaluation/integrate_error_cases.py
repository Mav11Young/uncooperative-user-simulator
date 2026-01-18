"""
整合错误case的simulation对话数据和evaluation数据

使用方法:
    python integrate_error_cases.py [--source SOURCE_FILE] [--target TARGET_FILE] 
                                    [--simulation-dir SIMULATION_DIR] 
                                    [--eval-dir EVAL_DIR]
                                    [--output OUTPUT_FILE]

示例:
    python integrate_error_cases.py
    python integrate_error_cases.py --source path/to/source.xlsx --target path/to/target.xlsx
"""
import json
import os
import sys
import argparse
from pathlib import Path
from typing import Dict, List, Any, Optional

# 添加项目路径
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")

from user_simulator.evaluation.find_eval_diff_data import find_diff_cases

# 默认配置路径
DEFAULT_SIMULATION_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/simulations/Base-retail"
DEFAULT_EVAL_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v3/GPT4.1/raw/Base-retail"

# 默认实验配置（与find_eval_diff_data.py中的配置保持一致）
DEFAULT_SOURCE_FILE = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v3/GPT4.1/details/Base-retail/trial_2_llm_agent_qwen3-moe-235b_user_simulator_qwen-2.5-72b_temperature0.2.xlsx"
DEFAULT_TARGET_FILE = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v3/GPT4.1/details/Base-retail/trial_2_llm_agent_qwen3-moe-235b_prompt_stack_user_simulator_tool_v1_qwen-2.5-72b_temperature0.2.xlsx"


def load_simulation_data(file_path: str) -> Dict[str, Any]:
    """加载simulation JSON数据"""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Simulation file not found: {file_path}")
    
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_evaluation_data(file_path: str) -> List[Dict[str, Any]]:
    """加载evaluation JSON数据"""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Evaluation file not found: {file_path}")
    
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_task_by_id(tasks: List[Dict[str, Any]], task_id: str) -> Optional[Dict[str, Any]]:
    """根据task_id获取task数据"""
    for task in tasks:
        if str(task.get("id")) == str(task_id):
            return task
    return None


def get_simulation_by_task_trial(
    simulations: List[Dict[str, Any]], 
    task_id: str, 
    trial: int
) -> Optional[Dict[str, Any]]:
    """根据task_id和trial获取simulation数据"""
    for sim in simulations:
        if str(sim.get("task_id")) == str(task_id) and sim.get("trial") == trial:
            return sim
    return None


def get_evaluation_by_task_trial(
    evaluations: List[Dict[str, Any]], 
    task_id: str, 
    trial: int
) -> Optional[Dict[str, Any]]:
    """根据task_id和trial获取evaluation数据"""
    for eval_item in evaluations:
        if str(eval_item.get("task_id")) == str(task_id) and eval_item.get("trial") == trial:
            return eval_item
    return None


def integrate_error_cases(
    error_cases: Dict[str, List[int]],
    simulation_data: Dict[str, Any],
    evaluation_data: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    整合错误case的simulation和evaluation数据
    
    Args:
        error_cases: {Task ID: [Trial1, Trial2, ...]} 格式的错误case字典
        simulation_data: 完整的simulation JSON数据
        evaluation_data: 完整的evaluation JSON数据列表
        
    Returns:
        整合后的数据列表，每个元素包含一个错误case的完整信息
    """
    integrated_cases = []
    
    tasks = simulation_data.get("tasks", [])
    simulations = simulation_data.get("simulations", [])
    
    # 排序：将task_id转换为字符串后排序
    sorted_items = sorted(
        error_cases.items(), 
        key=lambda x: int(str(x[0])) if str(x[0]).isdigit() else str(x[0])
    )
    
    for task_id, trials in sorted_items:
        task_id_str = str(task_id)
        # 获取task信息
        task = get_task_by_id(tasks, task_id_str)
        if task is None:
            print(f"Warning: Task {task_id_str} not found in simulation data")
            continue
        
        for trial in trials:
            # 获取simulation数据
            sim = get_simulation_by_task_trial(simulations, task_id_str, trial)
            if sim is None:
                print(f"Warning: Simulation for Task {task_id_str}, Trial {trial} not found")
                continue
            
            # 获取evaluation数据
            eval_item = get_evaluation_by_task_trial(evaluation_data, task_id_str, trial)
            if eval_item is None:
                print(f"Warning: Evaluation for Task {task_id_str}, Trial {trial} not found")
                continue
            
            # 精简task数据：只保留user_scenario的instructions部分
            simplified_task = {}
            user_scenario = task.get("user_scenario", {})
            if user_scenario:
                instructions = user_scenario.get("instructions", {})
                if instructions:
                    # 删除domain字段（如果存在）
                    simplified_instructions = {k: v for k, v in instructions.items() if k != "domain"}
                    simplified_task["user_scenario"] = {"instructions": simplified_instructions}
            
            # 精简simulation数据：只保留user和assistant的对话内容
            messages = sim.get("messages", [])
            simplified_messages = []
            for msg in messages:
                role = msg.get("role", "")
                # 只保留user和assistant的消息，过滤掉tool
                if role in ["user", "assistant"]:
                    simplified_messages.append({
                        "role": role,
                        "content": msg.get("content", "")
                    })
            
            simplified_simulation = {
                "messages": simplified_messages
            }
            
            # 整合数据
            integrated_case = {
                "task_id": task_id_str,
                "trial": int(trial) if not isinstance(trial, int) else trial,
                "task": simplified_task,  # 精简后的task信息（只包含user_scenario.instructions）
                "simulation": simplified_simulation,  # 精简后的simulation数据（只包含user和assistant的messages）
                "evaluation": eval_item  # 完整的evaluation数据（包含checklist, pred_dict, raw_text等）
            }
            
            integrated_cases.append(integrated_case)
    
    return integrated_cases


def parse_args():
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description="整合错误case的simulation对话数据和evaluation数据",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 使用默认配置
  python integrate_error_cases.py
  
  # 指定source和target文件
  python integrate_error_cases.py --source path/to/source.xlsx --target path/to/target.xlsx
  
  # 指定所有参数
  python integrate_error_cases.py \\
    --source path/to/source.xlsx \\
    --target path/to/target.xlsx \\
    --simulation-dir path/to/simulations \\
    --eval-dir path/to/evaluations \\
    --output path/to/output.json
        """
    )
    
    parser.add_argument(
        "--source",
        type=str,
        default=DEFAULT_SOURCE_FILE,
        help=f"Source评估结果Excel文件路径 (默认: {DEFAULT_SOURCE_FILE})"
    )
    
    parser.add_argument(
        "--target",
        type=str,
        default=DEFAULT_TARGET_FILE,
        help=f"Target评估结果Excel文件路径 (默认: {DEFAULT_TARGET_FILE})"
    )
    
    parser.add_argument(
        "--simulation-dir",
        type=str,
        default=DEFAULT_SIMULATION_BASE_DIR,
        help=f"Simulation数据目录 (默认: {DEFAULT_SIMULATION_BASE_DIR})"
    )
    
    parser.add_argument(
        "--eval-dir",
        type=str,
        default=DEFAULT_EVAL_BASE_DIR,
        help=f"Evaluation数据目录 (默认: {DEFAULT_EVAL_BASE_DIR})"
    )
    
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="输出文件路径 (默认: 在eval-dir目录下自动生成)"
    )
    
    parser.add_argument(
        "--source-reward",
        type=str,
        choices=["correct", "incorrect", "none"],
        default="none",
        help="Source的Reward要求: correct(必须正确), incorrect(必须错误), none(不检查) (默认: none)"
    )
    
    parser.add_argument(
        "--target-reward",
        type=str,
        choices=["correct", "incorrect", "none"],
        default="incorrect",
        help="Target的Reward要求: correct(必须正确), incorrect(必须错误), none(不检查) (默认: incorrect)"
    )
    
    return parser.parse_args()


def main():
    """主函数"""
    args = parse_args()
    
    # 解析Reward要求
    source_reward_required = None
    if args.source_reward == "correct":
        source_reward_required = True
    elif args.source_reward == "incorrect":
        source_reward_required = False
    
    target_reward_required = None
    if args.target_reward == "correct":
        target_reward_required = True
    elif args.target_reward == "incorrect":
        target_reward_required = False
    
    # 根据target文件名确定simulation和evaluation文件名
    target_basename = os.path.basename(args.target).replace(".xlsx", ".json")
    simulation_file = os.path.join(args.simulation_dir, target_basename)
    eval_file = os.path.join(args.eval_dir, target_basename)
    
    # 确定输出文件路径
    if args.output:
        output_file = args.output
    else:
        output_file = os.path.join(
            args.eval_dir,
            f"error_cases_integrated_{os.path.basename(args.target).replace('.xlsx', '')}.json"
        )
    
    print("=" * 80)
    print("开始整合错误case数据")
    print("=" * 80)
    print(f"\n配置:")
    print(f"  Source文件: {args.source}")
    print(f"  Target文件: {args.target}")
    print(f"  Simulation文件: {simulation_file}")
    print(f"  Evaluation文件: {eval_file}")
    print(f"  输出文件: {output_file}")
    print(f"  Source Reward要求: {args.source_reward}")
    print(f"  Target Reward要求: {args.target_reward}")
    
    # 1. 获取错误case列表
    print("\n[1/4] 查找错误case...")
    if not os.path.exists(args.source):
        print(f"Error: Source file not found: {args.source}")
        sys.exit(1)
    
    if not os.path.exists(args.target):
        print(f"Error: Target file not found: {args.target}")
        sys.exit(1)
    
    error_cases = find_diff_cases(
        args.source, 
        args.target, 
        source_reward_required=source_reward_required, 
        target_reward_required=target_reward_required
    )
    
    print(f"找到 {len(error_cases)} 个Task ID的错误case")
    total_trials = sum(len(trials) for trials in error_cases.values())
    print(f"总共 {total_trials} 个错误trial")
    
    # 2. 加载simulation数据
    print(f"\n[2/4] 加载simulation数据: {simulation_file}")
    simulation_data = load_simulation_data(simulation_file)
    print(f"  加载了 {len(simulation_data.get('tasks', []))} 个tasks")
    print(f"  加载了 {len(simulation_data.get('simulations', []))} 个simulations")
    
    # 3. 加载evaluation数据
    print(f"\n[3/4] 加载evaluation数据: {eval_file}")
    evaluation_data = load_evaluation_data(eval_file)
    print(f"  加载了 {len(evaluation_data)} 个evaluation记录")
    
    # 4. 整合数据
    print(f"\n[4/4] 整合错误case数据...")
    integrated_cases = integrate_error_cases(error_cases, simulation_data, evaluation_data)
    print(f"  成功整合 {len(integrated_cases)} 个错误case")
    
    # 5. 保存结果
    print(f"\n保存整合结果到: {output_file}")
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(integrated_cases, f, indent=2, ensure_ascii=False)
    
    print("\n" + "=" * 80)
    print("整合完成！")
    print("=" * 80)
    print(f"\n输出文件: {output_file}")
    print(f"包含 {len(integrated_cases)} 个错误case")
    print("\n每个case包含以下字段:")
    print("  - task_id: 任务ID")
    print("  - trial: 试验编号")
    print("  - task: 精简的任务信息（只包含user_scenario.instructions，已删除domain字段）")
    print("  - simulation: 精简的模拟对话数据（只包含user和assistant的messages，已过滤tool消息）")
    print("  - evaluation: 完整的评估数据（包含checklist, pred_dict, raw_text等）")


if __name__ == "__main__":
    main()

