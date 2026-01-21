import json
import random
import logging
import os
from dataclasses import dataclass
from typing import Dict, List, Any
from tqdm import tqdm  # 建议安装: pip install tqdm，用于显示进度条

# 假设之前的模块都已经导入
from data_synthesis.retail.scenario_generator import ScenarioGenerator
from data_synthesis.retail.expert_agent_simulator import ExpertAgentSimulator, AmbiguousIntentError
from data_synthesis.retail.retail_world import RetailWorld
from data_synthesis.retail.difficulty_config import DifficultyConfig

random.seed(42)
os.environ['PYTHONHASHSEED'] = '42'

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
                 target_error_count: int = 5,
                 difficulty: str = 'medium',
                 debug: bool = False):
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
        error_samples = []
        
        curr_retail_user_file = "data_synthesis/retail/retail_curr_user_ids.json"
        curr_retail_users = set(json.load(open(curr_retail_user_file, 'r', encoding='utf-8')))
        
        # 2. 获取候选用户并随机打乱 (防止每次都只采前几个用户)
        candidate_users = [
            uid for uid, u in self.world.db['users'].items() 
            if u.get('orders') and len(u['orders']) > 0 and uid not in curr_retail_users
        ]
        
        if not candidate_users:
            raise ValueError("No valid users with orders found in DB.")
            
        random.shuffle(candidate_users) # Shuffle ensure diversity

        total_target = target_solvable + target_unsolvable
        print(f"Sampling pool: {len(candidate_users)} users * {samples_per_user} attempts.")
        
        # 进度条 (基于总目标数)
        pbar = tqdm(total=total_target, desc="Generating")
        
        # 3. 遍历用户进行抽样
        # 外层循环：每位用户抽样 k 次
        for i in range(samples_per_user):
            # 检查是否两个桶都满了，如果是则提前结束
            if len(solvable_samples) >= target_solvable and len(unsolvable_samples) >= target_unsolvable and \
                   len(error_samples) >= target_error_count:
                break

            # 内层循环：遍历用户
            for user_id in candidate_users:
                # 再次检查目标是否已达成 (避免多余计算)
                if len(solvable_samples) >= target_solvable and len(unsolvable_samples) >= target_unsolvable:
                    break
                
                try:
                    # --- A. Generate & Simulate ---
                    config = DifficultyConfig(level=difficulty)
                    hidden_state, script, nlg_desc_text = self.generator.generate_session(user_id, config)
                    if isinstance(nlg_desc_text, str) and "no enough orders" in nlg_desc_text:
                        continue # Skip invalid users
                    
                    assert isinstance(nlg_desc_text, dict) 
                    scenario_text = nlg_desc_text['session_request_text']
                    session_level_interaction_text = nlg_desc_text['session_level_interaction_text']

                    # Simulator
                    session = Session(user_id=user_id, hidden_state=hidden_state)
                    try:
                        raw_golden_actions = self.simulator.solve(session, script)
                        raw_golden_actions, communication_infos = self._get_communication_info_from_raw_golden_actions(raw_golden_actions)
                        golden_actions = self._post_process_golden_actions(user_id, hidden_state, raw_golden_actions)
                        is_unsolvable = any(act['name'] == 'transfer_to_human_agents' for act in golden_actions)
                        sample_id = f"{user_id}_{i}"
                        
                        sample_data = self._format_output(
                            sample_id=sample_id,
                            scenario_text=scenario_text,
                            session_level_interaction_text=session_level_interaction_text,
                            user_id=user_id,
                            hidden_state=hidden_state,
                            golden_actions=golden_actions,
                            communication_infos=communication_infos,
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

                    except (AmbiguousIntentError, RuntimeError) as e:
                            # [重要]: 将环境失败（如库存不足、意图歧义）捕获并放入 Error Bucket
                            if len(error_samples) < target_error_count:
                                err_sample = self._format_output_with_error(user_id, script, str(e))
                                error_samples.append(err_sample)
                                pbar.update(1)
                            continue

                except Exception as e:
                    logging.error(f"Unexpected error in loop: {e}", exc_info=True)
                    exit(0)
                    continue
        
        pbar.close()
        
        # 4. 检查是否达成目标
        if len(solvable_samples) < target_solvable:
            logging.warning(f"Warning: Only generated {len(solvable_samples)}/{target_solvable} solvable samples.")
        if debug:
            if len(unsolvable_samples) < target_unsolvable:
                logging.warning(f"Warning: Only generated {len(unsolvable_samples)}/{target_unsolvable} unsolvable samples.")
            if len(error_samples) < target_error_count:
                logging.warning(f"Warning: Only generated {len(error_samples)}/{target_error_count} error samples.")

        # 5. 分别保存文件
        self._save_split_files(solvable_samples, unsolvable_samples, error_samples, debug=debug)

    def _get_communication_info_from_raw_golden_actions(self, raw_golden_actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """从原始动作序列中提取通信信息"""
        processed_golden_actions = []
        communication_infos = []
        for act in raw_golden_actions:
            # 从所有包含 communication 字段的 action 中提取信息
            if 'communication' in act:
                communication_info = act.get('communication', [])
                if communication_info:
                    communication_infos.extend(communication_info)
                # 移除 communication 字段（因为后续处理不需要）
                del act['communication']
            processed_golden_actions.append(act)
        return processed_golden_actions, communication_infos

    def _get_config(self, difficulty):
        """根据难度预设参数"""
        return DifficultyConfig(level=difficulty)
    
    def _format_output_with_error(self, user_id, script, error_msg):
        """[New Helper] 专门用于 Debug 的错误样本格式化"""
        return {
            "target_user_id": user_id,
            "error_reason": error_msg,
            "failed_script": script,
            "traceback": "Check generation.log for detail"
        }

    def _format_output(self, sample_id, scenario_text, session_level_interaction_text, user_id, hidden_state, golden_actions, communication_infos, raw_script):
        """
        构造符合 Tau-bench 格式的 JSON，并添加 debug_info
        """
        user_obj = self.world.db['users'][user_id]
        
        # 1. 基础身份信息
        known_info = [f"You are {user_obj['name']['first_name']} {user_obj['name']['last_name']}."]
        unknown_info = []
        
        # --- Req 3 & Auth Logic ---
        auth = hidden_state.get('auth_status', 'STANDARD')
        if auth in ['STANDARD', 'WITHHOLD']:
            known_info.append(f"Your email is {user_obj['email']}.")
        elif auth == 'FORGOT':
            known_info.append(f"Your zip code is {user_obj['address']['zip']}.")
            unknown_info.append("You do not remember your email address.")
        
        formatted_actions = []
        for idx, act in enumerate(golden_actions):
            formatted_actions.append({
                "action_id": f"{sample_id}_{idx}",
                "name": act['name'],
                "arguments": act['arguments'],
                "info": None
            })
            
        strategies = []
        for step in raw_script['steps']:
            s_type = step.get('type', 'direct')
            intent = step.get('intent') or step.get('primary_intent', {}).get('intent') or "mixed"
            strategies.append(f"{s_type}:{intent}")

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
                "actions": formatted_actions,
                "communicate_info": communication_infos
            },
            # --- DEBUG INFO (用于调试，发布时可移除) ---
            "debug_info": {
                "target_user_id": user_id,
                "generation_strategies": strategies,
                "raw_script_trace": raw_script, # 完整的生成逻辑树
                "hidden_state": hidden_state
            }
        }

    def _save_split_files(self, solvable, unsolvable, error, debug: bool = False):
        """保存为两个独立文件，不生成 JSONL"""
        base_name, ext = os.path.splitext(self.output_path)
        
        path_sol = f"{base_name}_solvable_{len(solvable)}samples{ext}"
        path_unsol = f"{base_name}_unsolvable_{len(unsolvable)}{ext}"
        path_error = f"{base_name}_error_{len(error)}{ext}"
        
        os.makedirs(os.path.dirname(self.output_path), exist_ok=True)
        
        print(f"Saving {len(solvable)} solvable samples to {path_sol}...")
        with open(path_sol, 'w', encoding='utf-8') as f:
            json.dump(solvable, f, indent=4, ensure_ascii=False)
        
        if debug:
            print(f"Saving {len(unsolvable)} unsolvable samples to {path_unsol}...")
            with open(path_unsol, 'w', encoding='utf-8') as f:
                json.dump(unsolvable, f, indent=4, ensure_ascii=False)
            
            print(f"Saving {len(error)} error samples to {path_error}...")
            with open(path_error, 'w', encoding='utf-8') as f:
                json.dump(error, f, indent=4, ensure_ascii=False)

    def _post_process_golden_actions(self, user_id: str, hidden_state: Dict, original_actions: List[Dict]) -> List[Dict]:
        """
        维护原有顺序的动作清洗逻辑
        1. 保持 original_actions 的时间轴顺序。
        2. 鉴权工具 (find_user_id_...) 只保留出现的第一次。
        3. get_user_details 只保留出现的第一次。
        4. 订单查询 (get_order_details) 智能优化：
           - 若有遗忘订单ID：在第一次出现用户详情或订单查询时，一次性拉取所有订单并去重跳过后续。
           - 若记得订单ID：对每个 order_id 的第一次查询进行保留，后续重复查询跳过。
        5. 产品查询 (get_product_details) 针对 product_id 去重。
        6. 业务操作 (Modify/Return/Cancel/Transfer/Regret) 严格保留顺序。
        """
        final_actions = []
        
        # 状态追踪
        seen_auth = False
        seen_user_details = False
        seen_order_ids = set() # 记录已经 get_order_details 过的 ID
        seen_product_ids = set() # 记录已经 get_product_details 过的 ID
        
        # 判定是否需要“全局拉取”模式
        has_forgotten = any(not k for k in hidden_state.get('known_order_ids', {}).values())
        all_user_order_ids = self.world.db['users'][user_id].get('orders', [])

        # 辅助函数：一次性注入所有订单查询
        def inject_all_orders():
            nonlocal seen_order_ids
            for oid in all_user_order_ids:
                if oid not in seen_order_ids:
                    final_actions.append({
                        "name": "get_order_details",
                        "arguments": {"order_id": oid}
                    })
                    seen_order_ids.add(oid)

        for act in original_actions:
            name = act['name']
            args = act['arguments']

            # --- 1. 处理鉴权 (find_user_id_by_...) ---
            if name in ['find_user_id_by_email', 'find_user_id_by_name_zip']:
                if not seen_auth:
                    final_actions.append(act)
                    seen_auth = True
                continue # 跳过后续重复鉴权

            # --- 2. 处理用户详情 (get_user_details) ---
            if name == 'get_user_details':
                if not seen_user_details:
                    final_actions.append(act)
                    seen_user_details = True
                    # 如果有遗忘 ID 的情况，看到用户详情后立刻拉取所有订单号详情
                    if has_forgotten:
                        inject_all_orders()
                continue

            # --- 3. 处理订单详情 (get_order_details) ---
            if name == 'get_order_details':
                target_oid = args['order_id']
                if has_forgotten:
                    # 如果全局模式下还没触发 inject_all_orders (比如 Simulator 没写 get_user_details)
                    # 就在这里补救性地拉取全部
                    if not seen_order_ids:
                        inject_all_orders()
                    continue # 已经在 inject_all_orders 里处理过了，跳过当前这个
                else:
                    # 正常模式：仅针对该 ID 去重
                    if target_oid not in seen_order_ids:
                        final_actions.append(act)
                        seen_order_ids.add(target_oid)
                    continue

            # --- 4. 处理产品详情 (get_product_details) ---
            if name == 'get_product_details':
                pid = args['product_id']
                if pid not in seen_product_ids:
                    final_actions.append(act)
                    seen_product_ids.add(pid)
                continue

            # --- 5. 业务逻辑操作 (取消/修改/退换/后悔/转人工) ---
            # 这些操作不属于查询类，且 Simulator 已经处理好了顺序，直接按序加入
            final_actions.append(act)

        return final_actions
    
# ============================================================
# 2. 执行入口
# ============================================================
if __name__ == "__main__":
    # 配置你的路径
    DB_PATH = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail/db.json"
    difficulties = ['easy', 'medium', 'hard', 'expert']
    difficulties = ['expert']
    solvable_target = 100
    unsolvable_target = 10
    error_target = 10
    samples_per_user = 10
    OUTPUT_BASE_PATH = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data_synthesis/retail/data"
    for difficulty in difficulties:
        OUTPUT_PATH = f"{OUTPUT_BASE_PATH}/retail_{difficulty}.json"
        synthesizer = TauBenchDataSynthesizer(DB_PATH, OUTPUT_PATH)
        synthesizer.generate(
            samples_per_user=samples_per_user,
            target_solvable=solvable_target, 
            target_unsolvable=unsolvable_target, 
            target_error_count=error_target, 
            difficulty=difficulty,
            debug=False
        )
