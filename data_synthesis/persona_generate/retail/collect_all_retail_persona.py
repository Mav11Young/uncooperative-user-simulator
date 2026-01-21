#!/usr/bin/env python3
"""
从 tasks.json 中提取所有的 task_instructions，去重并保存。
"""
import json
from pathlib import Path
from typing import List, Set


def collect_task_instructions(tasks_file: str, output_file: str) -> None:
    """
    从 tasks.json 中提取所有 task_instructions，去重并保存。
    
    Args:
        tasks_file: tasks.json 文件路径
        output_file: 输出文件路径
    """
    # 读取 tasks.json
    with open(tasks_file, 'r', encoding='utf-8') as f:
        tasks = json.load(f)
    
    # 提取所有 task_instructions
    task_instructions: Set[str] = set()
    
    for task in tasks:
        try:
            task_instruction = task.get('user_scenario', {}).get('instructions', {}).get('task_instructions')
            if task_instruction is not None:
                task_instruction = task_instruction.strip()
                # 过滤空字符串和只有"."的字符串
                if task_instruction and task_instruction != '.':
                    task_instructions.add(task_instruction)
        except (KeyError, AttributeError, TypeError):
            # 跳过格式不正确的任务
            continue
    
    # 转换为排序后的列表
    unique_instructions: List[str] = sorted(list(task_instructions))
    
    # 保存到文件
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(unique_instructions, f, ensure_ascii=False, indent=2)
    
    print(f"提取完成: 共找到 {len(unique_instructions)} 条唯一的 task_instructions")
    print(f"已保存到: {output_file}")


if __name__ == '__main__':
    tasks_file = '/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail/tasks.json'
    output_file = '/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data_synthesis/persona_generate/retail_task_instructions.json'
    
    collect_task_instructions(tasks_file, output_file)

