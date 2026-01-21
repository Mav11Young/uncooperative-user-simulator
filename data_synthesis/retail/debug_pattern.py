"""
调试脚本：用于逐一验证每个 flow pattern 的生成任务合理性/正确性

用法示例：
    python -m data_synthesis.retail.debug_pattern \
        --flow_type state_dependent \
        --condition_type status_check \
        --pattern_type rejection \
        --user_id user_123 \
        --order_id order_456 \
        --output debug_output.json
"""

import json
import random
import os
import argparse
from typing import Dict, List, Any, Optional
from dataclasses import dataclass

from data_synthesis.retail.scenario_generator import ScenarioGenerator
from data_synthesis.retail.expert_agent_simulator import ExpertAgentSimulator, AmbiguousIntentError
from data_synthesis.retail.retail_world import RetailWorld
from data_synthesis.retail.difficulty_config import DifficultyConfig

random.seed(42)
os.environ['PYTHONHASHSEED'] = '42'


@dataclass
class Session:
    """Simulator 需要的会话上下文对象"""
    user_id: str
    hidden_state: Dict


class PatternDebugger:
    """调试器：用于验证特定 pattern 的生成和验证"""
    
    def __init__(self, db_path: str):
        print(f"Loading RetailWorld from {db_path}...")
        self.world = RetailWorld(db_path=db_path)
        self.generator = ScenarioGenerator(self.world)
        self.simulator = ExpertAgentSimulator(self.world)
        
    def debug_pattern(
        self,
        flow_type: str,
        condition_type: Optional[str] = None,
        pattern_type: Optional[str] = None,
        user_id: Optional[str] = None,
        order_id: Optional[str] = None,
        config: Optional[DifficultyConfig] = None,
        max_retries: int = 50,
        require_success: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        调试指定的 pattern
        
        Args:
            flow_type: Flow 类型 (state_dependent, fallback, atomic, independent_multi, 
                      bulk_update, regret, direct)
            condition_type: 条件类型 (仅用于 state_dependent: status_check, total_amount_check, 
                          item_count_check, has_tracking_check, payment_method_check)
            pattern_type: Pattern 类型 (仅用于 state_dependent: rejection, correction, 
                         downgrade, upgrade)
            user_id: 用户 ID（可选，如果未指定则随机选择）
            order_id: 订单 ID（可选，如果未指定则从用户订单中随机选择）
            config: 难度配置（可选）
            max_retries: 最大重试次数（仅在 require_success=True 时有效）
            require_success: 是否只返回成功的样本（如果为 True，会重试直到成功或达到最大重试次数）
        
        Returns:
            包含调试信息的字典，如果 require_success=True 且所有重试都失败则返回 None
        """
        # 获取候选用户列表（用于重试）
        candidate_users = [
            uid for uid, u in self.world.db['users'].items()
            if u.get('orders') and len(u['orders']) > 0
        ]
        if not candidate_users:
            raise ValueError("No valid users with orders found in DB.")
        
        # 重试循环
        for attempt in range(max_retries):
            try:
                # 1. 选择用户（如果指定了 user_id 且是第一次尝试，使用指定的；否则随机选择）
                if user_id is None or attempt > 0:
                    current_user_id = random.choice(candidate_users)
                else:
                    current_user_id = user_id
                
                user = self.world.db['users'].get(current_user_id)
                if not user:
                    if user_id is None or attempt > 0:
                        continue  # 重试下一个用户
                    else:
                        raise ValueError(f"User {user_id} not found.")
                
                # 2. 选择订单（如果指定了 order_id 且是第一次尝试，使用指定的；否则随机选择）
                available_orders = [
                    oid for oid in user['orders']
                    if not self.world.db['orders'][oid]['status'] == 'canceled'
                ]
                if not available_orders:
                    if user_id is None or attempt > 0:
                        continue  # 重试下一个用户
                    else:
                        raise ValueError(f"User {current_user_id} has no available orders.")
                
                if order_id is None or attempt > 0:
                    current_order_id = random.choice(available_orders)
                elif order_id not in available_orders:
                    raise ValueError(f"Order {order_id} not found or is canceled.")
                else:
                    current_order_id = order_id
                
                real_order = self.world.db['orders'][current_order_id]
                
                # 3. 生成配置
                if config is None:
                    current_config = DifficultyConfig(level='medium')
                else:
                    # 创建配置副本，避免修改原始配置
                    current_config = DifficultyConfig(
                        level=config.level,
                        num_tasks=config.num_tasks,
                        condition_prob=config.condition_prob,
                        complex_constraints=config.complex_constraints,
                        prob_auth_forgot=config.prob_auth_forgot,
                        prob_auth_withhold=config.prob_auth_withhold,
                        prob_forget_order_id=config.prob_forget_order_id
                    )
                
                # 4. 确保 num_tasks = 1 (debug 模式下只生成一个任务)
                current_config.num_tasks = 1
                
                # 5. 使用 ScenarioGenerator 的 debug 模式生成
                hidden_state, script, scenario_text = self.generator.generate_session(
                    user_id=current_user_id,
                    config=current_config,
                    debug=True,
                    debug_flow_type=flow_type,
                    debug_condition_type=condition_type,
                    debug_pattern_type=pattern_type
                )
                
                # 6. 验证 script 中只有一个 step 且类型正确
                if len(script['steps']) != 1:
                    if require_success:
                        continue  # 重试
                    else:
                        raise ValueError(f"Expected 1 step in debug mode, got {len(script['steps'])}")
                
                step = script['steps'][0]
                
                # 7. 从生成的 script 中获取订单信息
                script_order_id = step.get('target_order_id', current_order_id)
                if script_order_id != current_order_id:
                    current_order_id = script_order_id
                    real_order = self.world.db['orders'][current_order_id]
                    user = self.world.db['users'][real_order['user_id']]
                
                # 收集订单信息（用于调试）
                order_info = {
                    "order_id": current_order_id,
                    "status": real_order['status'],
                    "item_count": len(real_order['items']),
                    "total_amount": sum(item['price'] for item in real_order['items']),
                    "has_tracking": len(real_order.get('fulfillments', [])) > 0 and \
                                   any(f.get('tracking_id') for f in real_order.get('fulfillments', [])),
                    "payment_method": None
                }
                
                # 获取支付方式信息
                payment_history = real_order.get('payment_history', [])
                if payment_history:
                    payment_id = payment_history[0].get('payment_method_id', '')
                    payment_method = user.get('payment_methods', {}).get(payment_id, {})
                    order_info["payment_method"] = payment_method.get('source', 'unknown')
                
                # 8. 计算条件值（用于验证，仅当 state_dependent 时）
                condition_value = None
                if flow_type == 'state_dependent' and condition_type:
                    if condition_type == 'status_check':
                        condition_value = real_order['status'] == 'pending'
                    elif condition_type == 'total_amount_check':
                        condition_value = order_info['total_amount'] >= 100.0
                    elif condition_type == 'item_count_check':
                        condition_value = order_info['item_count'] == 1
                    elif condition_type == 'has_tracking_check':
                        condition_value = order_info['has_tracking']
                    elif condition_type == 'payment_method_check':
                        condition_value = order_info['payment_method'] == 'gift_card'
                
                # 9. 运行 simulator 验证
                session = Session(user_id=current_user_id, hidden_state=hidden_state)
                simulation_result = {
                    "success": False,
                    "error": None,
                    "actions": None,
                    "action_count": 0
                }
                
                try:
                    actions = self.simulator.solve(session, script)
                    simulation_result["success"] = True
                    simulation_result["actions"] = actions
                    simulation_result["action_count"] = len(actions)
                    
                    # 提取 communication 信息（从所有包含 communication 字段的 action 中）
                    communication_infos = []
                    for act in actions:
                        if 'communication' in act:
                            comm_info = act.get('communication', [])
                            if comm_info:
                                communication_infos.extend(comm_info)
                    simulation_result["communication_infos"] = communication_infos
                    
                    # 检查是否包含 transfer_to_human_agents（表示不可解）
                    has_transfer = any(
                        action.get('name') == 'transfer_to_human_agents' 
                        for action in actions
                    )
                    simulation_result["has_transfer_to_human"] = has_transfer
                    simulation_result["is_solvable"] = not has_transfer
                    
                except AmbiguousIntentError as e:
                    simulation_result["error"] = f"AmbiguousIntentError: {str(e)}"
                    simulation_result["communication_infos"] = []
                    simulation_result["has_transfer_to_human"] = None
                    simulation_result["is_solvable"] = False
                except RuntimeError as e:
                    simulation_result["error"] = f"RuntimeError: {str(e)}"
                    simulation_result["communication_infos"] = []
                    simulation_result["has_transfer_to_human"] = None
                    simulation_result["is_solvable"] = False
                except Exception as e:
                    simulation_result["error"] = f"Exception: {type(e).__name__}: {str(e)}"
                    simulation_result["communication_infos"] = []
                    simulation_result["has_transfer_to_human"] = None
                    simulation_result["is_solvable"] = False
                
                # 10. 如果要求成功但验证失败，或者包含 transfer_to_human_agents，继续重试
                if require_success:
                    if not simulation_result["success"]:
                        continue
                    if not simulation_result.get("is_solvable", True):
                        # 如果包含 transfer_to_human_agents，继续重试
                        continue
                
                # 11. 构建调试输出
                debug_output = {
                    "debug_info": {
                        "flow_type": flow_type,
                        "condition_type": condition_type,
                        "pattern_type": pattern_type,
                        "user_id": current_user_id,
                        "order_id": current_order_id,
                        "condition_value": condition_value,
                        "condition_result": "if_true" if condition_value else "if_false" if condition_value is not None else None,
                        "attempts": attempt + 1  # 记录尝试次数
                    },
                    "order_info": order_info,
                    "hidden_state": hidden_state,
                    "script": script,
                    "scenario_text": scenario_text,
                    "simulation_result": simulation_result,
                    "generated_step": step
                }
                
                return debug_output
                
            except Exception as e:
                # 如果是指定用户/订单的情况，直接抛出异常
                if user_id is not None and order_id is not None and attempt == 0:
                    raise
                # 否则继续重试
                if not require_success:
                    raise
                continue
        
        # 所有重试都失败了
        if require_success:
            return None
        else:
            raise RuntimeError(f"Failed after {max_retries} attempts")


def main():
    parser = argparse.ArgumentParser(
        description="调试脚本：验证各种 flow pattern 的生成和验证"
    )
    parser.add_argument(
        "--flow_type",
        type=str,
        required=True,
        choices=['state_dependent', 'fallback', 'atomic', 'independent_multi', 
                 'bulk_update', 'regret', 'direct'],
        help="Flow 类型"
    )
    parser.add_argument(
        "--condition_type",
        type=str,
        default=None,
        choices=['status_check', 'total_amount_check', 'item_count_check', 
                 'has_tracking_check', 'payment_method_check'],
        help="条件类型（仅用于 state_dependent flow）"
    )
    parser.add_argument(
        "--pattern_type",
        type=str,
        default=None,
        choices=['rejection', 'correction', 'downgrade', 'upgrade'],
        help="Pattern 类型（仅用于 state_dependent flow）"
    )
    parser.add_argument(
        "--user_id",
        type=str,
        default=None,
        help="用户 ID（可选，未指定则随机选择）"
    )
    parser.add_argument(
        "--order_id",
        type=str,
        default=None,
        help="订单 ID（可选，未指定则从用户订单中随机选择）"
    )
    parser.add_argument(
        "--db_path",
        type=str,
        default="/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail/db.json",
        help="数据库路径"
    )
    parser.add_argument(
        "--output",
        type=str,
        default="data_synthesis/retail/data/debug_pattern_output.json",
        help="输出 JSON 文件路径"
    )
    parser.add_argument(
        "--num_samples",
        type=int,
        default=10,
        help="为当前 flow / pattern 生成的样本数量（默认 1）"
    )
    parser.add_argument(
        "--difficulty",
        type=str,
        default="hard",
        choices=['easy', 'medium', 'hard', 'expert'],
        help="难度等级"
    )
    
    args = parser.parse_args()
    
    # 验证参数
    if args.flow_type == 'state_dependent':
        if args.condition_type is None or args.pattern_type is None:
            parser.error("--condition_type and --pattern_type are required for state_dependent flow")
    
    print(f"\n{'='*60}")
    print(f"调试 Flow: {args.flow_type}")
    if args.flow_type == 'state_dependent':
        print(f"  条件类型: {args.condition_type}")
        print(f"  Pattern 类型: {args.pattern_type}")
    print(f"{'='*60}\n")
    
    try:
        # 创建调试器
        debugger = PatternDebugger(args.db_path)
        
        # 创建配置
        config = DifficultyConfig(level=args.difficulty)
        
        # 运行调试（默认 require_success=True，确保只返回成功的样本）
        if args.num_samples <= 1:
            # 保持原有行为：仅生成 1 条样本，返回单个字典
            debug_output = debugger.debug_pattern(
                flow_type=args.flow_type,
                condition_type=args.condition_type,
                pattern_type=args.pattern_type,
                user_id=args.user_id,
                order_id=args.order_id,
                config=config,
                max_retries=50,
                require_success=True
            )
            
            # 检查是否成功生成
            if debug_output is None:
                print(f"❌ 调试失败: 在最大重试次数内无法生成成功的样本")
                return 1
            
            outputs_to_save: Any = debug_output
        else:
            # 生成多条样本：多次调用 debug_pattern，每次仍然是单条成功样本
            all_outputs: List[Dict[str, Any]] = []
            for idx in range(args.num_samples):
                debug_output = debugger.debug_pattern(
                    flow_type=args.flow_type,
                    condition_type=args.condition_type,
                    pattern_type=args.pattern_type,
                    user_id=args.user_id,
                    order_id=args.order_id,
                    config=config,
                    max_retries=50,
                    require_success=True
                )
                if debug_output is None:
                    print(f"⚠️ 第 {idx + 1} 个样本生成失败，在最大重试次数内未成功，跳过该样本")
                    continue
                # 记录样本序号，便于区分
                debug_output.setdefault("debug_info", {})["sample_index"] = idx + 1
                all_outputs.append(debug_output)
            
            if not all_outputs:
                print(f"❌ 调试失败: 无法生成任何成功样本（共尝试 {args.num_samples} 个样本）")
                return 1
            
            outputs_to_save = all_outputs
        
        # 保存输出（单样本为 dict，多样本为 list[dict]）
        output_dir = os.path.dirname(args.output)
        if output_dir and not os.path.exists(output_dir):
            os.makedirs(output_dir, exist_ok=True)
        
        with open(args.output, 'w', encoding='utf-8') as f:
            json.dump(outputs_to_save, f, indent=2, ensure_ascii=False)
        
        print(f"✅ 调试完成！结果已保存到: {args.output}\n")
        
        # 打印摘要
        print("📊 摘要:")
        # 为了兼容单样本 / 多样本，这里统一选择第一个样本进行展示
        if isinstance(outputs_to_save, list):
            first_output = outputs_to_save[0]
            total_samples = len(outputs_to_save)
        else:
            first_output = outputs_to_save
            total_samples = 1
        
        print(f"  生成样本数: {total_samples}")
        print(f"  Flow 类型: {first_output['debug_info']['flow_type']}")
        if first_output['debug_info']['condition_type']:
            print(f"  条件类型: {first_output['debug_info']['condition_type']}")
        if first_output['debug_info']['pattern_type']:
            print(f"  Pattern 类型: {first_output['debug_info']['pattern_type']}")
        print(f"  示例样本 用户 ID: {first_output['debug_info']['user_id']}")
        print(f"  示例样本 订单 ID: {first_output['debug_info']['order_id']}")
        if first_output['debug_info']['condition_value'] is not None:
            print(f"  条件值: {first_output['debug_info']['condition_value']}")
            print(f"  执行分支: {first_output['debug_info']['condition_result']}")
        print(f"  示例样本 订单状态: {first_output['order_info']['status']}")
        print(f"  示例样本 订单金额: ${first_output['order_info']['total_amount']:.2f}")
        print(f"  示例样本 物品数量: {first_output['order_info']['item_count']}")
        
        sim_result = first_output['simulation_result']
        if sim_result['success']:
            if sim_result.get('is_solvable', True):
                print(f"  ✅ 示例样本 Simulator 验证成功 (生成了 {sim_result['action_count']} 个 actions, solvable)")
            else:
                print(f"  ⚠️  示例样本 Simulator 验证成功但包含 transfer_to_human_agents (不可解)")
        else:
            print(f"  ❌ 示例样本 Simulator 验证失败: {sim_result['error']}")
        
        # 显示 communication 信息（示例样本）
        communication_infos = sim_result.get('communication_infos', [])
        if communication_infos:
            print(f"  📨 示例样本 Communication 信息: {communication_infos}")
        else:
            print(f"  📨 示例样本 Communication 信息: (无)")
        
        print(f"\n📝 示例样本 场景文本:")
        print(f"  {first_output['scenario_text']['session_request_text']}")
        
        if first_output['debug_info'].get('attempts', 1) > 1:
            print(f"\n🔄 示例样本 重试次数: {first_output['debug_info']['attempts']}")
        
    except Exception as e:
        print(f"❌ 调试失败: {e}")
        import traceback
        traceback.print_exc()
        return 1
    
    return 0


if __name__ == "__main__":
    exit(main())
