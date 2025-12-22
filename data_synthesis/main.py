import json
import random
import logging
import os
from dataclasses import dataclass
from typing import Dict, List, Any
from tqdm import tqdm  # 建议安装: pip install tqdm，用于显示进度条

# 假设之前的模块都已经导入
from data_synthesis.scenario_generator import ScenarioGenerator
from data_synthesis.expert_agent_simulator import ExpertAgentSimulator, AmbiguousIntentError
from data_synthesis.retail_world import RetailWorld
from data_synthesis.difficulty_config import DifficultyConfig

random.seed(42)

# ============================================================
# 0. 辅助结构: Session
# ============================================================
@dataclass
class Session:
    """Simulator 需要的会话上下文对象"""
    user_id: str
    hidden_state: Dict

# ============================================================
# 1. 数据合成器 (The Integrator)
# ============================================================
class TauBenchDataSynthesizer:
    def __init__(self, db_path: str, output_path: str):
        self.db_path = db_path
        self.output_path = output_path
        
        print(f"Loading RetailWorld from {db_path}...")
        self.world = RetailWorld(db_path=db_path)
        
        print("Initializing Generators and Simulators...")
        self.generator = ScenarioGenerator(self.world)
        self.simulator = ExpertAgentSimulator(self.world)
        
        # 配置日志
        logging.basicConfig(
            filename='generation.log', 
            level=logging.INFO, 
            format='%(asctime)s - %(levelname)s - %(message)s'
        )

    def generate(self, 
                 samples_per_user: int = 1, 
                 target_solvable: int = 50, 
                 target_unsolvable: int = 10, 
                 difficulty: str = 'medium'):
        """
        主生成循环 (Updated)
        
        Args:
            samples_per_user (k): 每位用户尝试生成的样本数
            target_solvable: 期望生成的可完成样本数量
            target_unsolvable: 期望生成的不可完成样本数量 (含 transfer 工具调用)
            difficulty: 难度设置
        """
        
        # 1. 准备 buckets
        solvable_samples = []
        unsolvable_samples = []
        
        # 2. 获取候选用户并随机打乱 (防止每次都只采前几个用户)
        candidate_users = [
            uid for uid, u in self.world.db['users'].items() 
            if u.get('orders') and len(u['orders']) > 0
        ]
        
        if not candidate_users:
            raise ValueError("No valid users with orders found in DB.")
            
        random.shuffle(candidate_users) # Shuffle ensure diversity

        total_target = target_solvable + target_unsolvable
        print(f"Goal: {target_solvable} Solvable, {target_unsolvable} Unsolvable.")
        print(f"Sampling pool: {len(candidate_users)} users * {samples_per_user} attempts.")
        
        # 进度条 (基于总目标数)
        pbar = tqdm(total=total_target, desc="Generating")
        
        # 3. 遍历用户进行抽样
        # 外层循环：每位用户抽样 k 次
        for i in range(samples_per_user):
            # 检查是否两个桶都满了，如果是则提前结束
            if len(solvable_samples) >= target_solvable and len(unsolvable_samples) >= target_unsolvable:
                break

            # 内层循环：遍历用户
            for user_id in candidate_users:
                # 再次检查目标是否已达成 (避免多余计算)
                if len(solvable_samples) >= target_solvable and len(unsolvable_samples) >= target_unsolvable:
                    break
                
                try:
                    # --- A. Generate & Simulate ---
                    config = DifficultyConfig(level=difficulty)
                    
                    # Generator
                    hidden_state, script, nlg_desc_text = self.generator.generate_session(user_id, config)
                    assert isinstance(nlg_desc_text, dict) 
                    
                    scenario_text = nlg_desc_text['session_request_text']
                    session_level_interaction_text = nlg_desc_text['session_level_interaction_text']
                    
                    if isinstance(scenario_text, str) and "no orders" in scenario_text:
                        continue # Skip invalid users

                    # Simulator
                    session = Session(user_id=user_id, hidden_state=hidden_state)
                    try:
                        raw_golden_actions = self.simulator.solve(session, script)
                        golden_actions = self._post_process_golden_actions(user_id, hidden_state, raw_golden_actions)
                    except AmbiguousIntentError:
                        continue # Skip ambiguous
                    except Exception as e:
                        logging.error(f"Simulator error for user {user_id}: {e}", exc_info=True)
                        raise

                    # --- B. Classify Solvability ---
                    # 检查 Action 序列中是否含有转人工操作
                    is_unsolvable = any(act['name'] == 'transfer_to_human_agents' for act in golden_actions)
                    
                    # 构造样本 ID (User_Idx)
                    sample_id = f"{user_id}_{i}"
                    
                    sample_data = self._format_output(
                        sample_id=sample_id,
                        scenario_text=scenario_text,
                        session_level_interaction_text=session_level_interaction_text,
                        user_id=user_id,
                        hidden_state=hidden_state,
                        golden_actions=golden_actions,
                        raw_script=script
                    )
                    
                    # --- C. Add to Bucket ---
                    if is_unsolvable:
                        if len(unsolvable_samples) < target_unsolvable:
                            unsolvable_samples.append(sample_data)
                            pbar.update(1)
                            pbar.set_postfix({"Sol": len(solvable_samples), "Unsol": len(unsolvable_samples)})
                    else:
                        if len(solvable_samples) < target_solvable:
                            solvable_samples.append(sample_data)
                            pbar.update(1)
                            pbar.set_postfix({"Sol": len(solvable_samples), "Unsol": len(unsolvable_samples)})

                except Exception as e:
                    logging.error(f"Unexpected error in loop: {e}", exc_info=True)
                    exit(0)
                    continue
        
        pbar.close()
        
        # 4. 检查是否达成目标
        if len(solvable_samples) < target_solvable:
            logging.warning(f"Warning: Only generated {len(solvable_samples)}/{target_solvable} solvable samples.")
        if len(unsolvable_samples) < target_unsolvable:
            logging.warning(f"Warning: Only generated {len(unsolvable_samples)}/{target_unsolvable} unsolvable samples.")

        # 5. 分别保存文件
        self._save_split_files(solvable_samples, unsolvable_samples)

    def _get_config(self, difficulty):
        """根据难度预设参数"""
        return DifficultyConfig(level=difficulty)

    def _format_output(self, sample_id, scenario_text, session_level_interaction_text, user_id, hidden_state, golden_actions, raw_script):
        """
        构造符合 Tau-bench 格式的 JSON，并添加 debug_info
        """
        # 1. 构造 Evaluation Criteria (Actions)
        formatted_actions = []
        for idx, act in enumerate(golden_actions):
            formatted_actions.append({
                "action_id": f"{sample_id}_{idx}",
                "name": act['name'],
                "arguments": act['arguments'],
                "info": None
            })

        # 2. 提取生成策略标签 (为了调试)
        strategies = []
        for step in raw_script['steps']:
            s_type = step.get('type', 'direct')
            intent = step.get('intent') or step.get('primary_intent', {}).get('intent') or "mixed"
            strategies.append(f"{s_type}:{intent}")

        # 3. 组装 user_scenario
        # 我们将 hidden_state 中的某些信息映射到 known_info/unknown_info
        user_obj = self.world.db['users'][user_id]
        known_info = [f"You are {user_obj['name']['first_name']} {user_obj['name']['last_name']}."]
        unknown_info = []
        
        # --- Auth Formatting ---
        auth = hidden_state.get('auth_status', 'STANDARD')
        if auth == 'STANDARD' or auth == 'WITHHOLD':
            known_info.append(f"Your email is {user_obj['email']}.")
        elif auth == 'FORGOT':
            known_info.append(f"Your zip code is {user_obj['address']['zip']}.")
            unknown_info.append("You do not remember your email.")
            
        return {
            "id": sample_id,
            "user_scenario": {
                "instructions": {
                    "task_instructions": session_level_interaction_text,
                    "domain": "retail",
                    "reason_for_call": scenario_text,
                    "known_info": " ".join(known_info),
                    "unknown_info": " ".join(unknown_info)
                }
            },
            "evaluation_criteria": {
                "actions": formatted_actions
            },
            # --- DEBUG INFO (用于调试，发布时可移除) ---
            "debug_info": {
                "target_user_id": user_id,
                "generation_strategies": strategies,
                "raw_script_trace": raw_script, # 完整的生成逻辑树
                "hidden_state": hidden_state
            }
        }

    def _save_split_files(self, solvable, unsolvable):
        """保存为两个独立文件，不生成 JSONL"""
        base_name, ext = os.path.splitext(self.output_path)
        
        path_sol = f"{base_name}_solvable{ext}"
        path_unsol = f"{base_name}_unsolvable{ext}"
        
        print(f"Saving {len(solvable)} solvable samples to {path_sol}...")
        with open(path_sol, 'w', encoding='utf-8') as f:
            json.dump(solvable, f, indent=4, ensure_ascii=False)
            
        print(f"Saving {len(unsolvable)} unsolvable samples to {path_unsol}...")
        with open(path_unsol, 'w', encoding='utf-8') as f:
            json.dump(unsolvable, f, indent=4, ensure_ascii=False)

    def _post_process_golden_actions(self, user_id: str, hidden_state: Dict, original_actions: List[Dict]) -> List[Dict]:
        """
        对 Simulator 生成的原始 Action 序列进行清洗和重组：
        1. 用户鉴权/详情查询去重 (Unique User Ops).
        2. 订单详情查询逻辑优化 (Smart Order Fetching).
           - 如果有任意一个任务忘记了 Order ID，则拉取该用户所有订单详情。
           - 否则，只保留原始序列中的订单查询，并去重。
        3. 保持具体的业务操作 (Modify/Return/etc.) 不变。
        """
        final_actions = []
        
        # 辅助集合用于去重
        seen_user_ops = set() # 存储 action name
        seen_order_ids = set() # 存储 order id
        
        # 分类容器
        auth_phase = []
        order_phase = []
        transaction_phase = []

        # 1. 提取非 Order/User 类的操作 (即 Transaction Phase: Modify, Return, Cancel, Transfer)
        #    这些操作必须保持原始顺序
        for act in original_actions:
            name = act['name']
            if name not in ['find_user_id_by_email', 'find_user_id_by_name_zip', 
                            'get_user_details', 'get_order_details']:
                transaction_phase.append(act)

        # 2. 构建 Auth Phase (用户鉴权与详情) - 严格去重，最多出现一次
        for act in original_actions:
            name = act['name']
            if name in ['find_user_id_by_email', 'find_user_id_by_name_zip', 'get_user_details']:
                if name not in seen_user_ops:
                    auth_phase.append(act)
                    seen_user_ops.add(name)

        # 3. 构建 Order Phase (智能订单查询)
        # 检查 hidden_state，看是否有任何一个涉及的任务是不记得 Order ID 的
        # known_order_ids 结构: {oid: bool}
        has_forgotten_any_id = any(not k for k in hidden_state.get('known_order_ids', {}).values())

        if has_forgotten_any_id:
            # 策略 A: 模糊查询模式 -> 获取该用户所有订单的详情
            user_orders = self.world.db['users'][user_id].get('orders', [])
            for oid in user_orders:
                if oid not in seen_order_ids:
                    order_phase.append({
                        "name": "get_order_details",
                        "arguments": {"order_id": oid}
                    })
                    seen_order_ids.add(oid)
        else:
            # 策略 B: 精确查询模式 -> 只保留 Simulator 生成过的查询，但去重
            for act in original_actions:
                if act['name'] == 'get_order_details':
                    oid = act['arguments']['order_id']
                    if oid not in seen_order_ids:
                        order_phase.append(act)
                        seen_order_ids.add(oid)

        # 4. 组装最终序列
        # 顺序: 找人 -> 查人 -> 查订单(所有/特定) -> 执行业务操作
        final_actions = auth_phase + order_phase + transaction_phase
        
        return final_actions

# ============================================================
# 2. 执行入口
# ============================================================
if __name__ == "__main__":
    # 配置你的路径
    DB_PATH = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail/db.json"
    OUTPUT_PATH = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data_synthesis/data/tau_retail_synthetic_data_v1.json"
    
    synthesizer = TauBenchDataSynthesizer(DB_PATH, OUTPUT_PATH)
    
    # 生成 10 条测试数据，难度设为 Hard 以测试复杂逻辑
    synthesizer.generate(samples_per_user=5, target_solvable=10, target_unsolvable=10, difficulty='hard')