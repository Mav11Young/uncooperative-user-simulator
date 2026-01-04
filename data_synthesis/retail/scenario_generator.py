import random
from typing import Dict, List, Any, Tuple
import copy
import re
import os
from data_synthesis.retail.difficulty_config import DifficultyConfig
import itertools

random.seed(42)
os.environ['PYTHONHASHSEED'] = '42'

class ConditionFactory:
    def __init__(self, world):
        self.world = world

    # =========================================================================
    # Group 1: Flow Logic (决定 "做什么" - 顶层结构)
    # =========================================================================

    def create_state_dependent_flow(self, order) -> Dict:
        """
        [Type 1] 状态依赖型 (State-Dependent Flow) - Enhanced
        根据订单状态决定操作路径。包含多种真实用户心理模式。
        """
        target_item = random.choice(order['items'])
        target_item_id = target_item['item_id']
        
        # 随机选择一种用户心理模式
        # 'rejection': 不想要了 -> Cancel / Return
        # 'correction': 选错了 -> Modify / Exchange
        # 'downgrade': 嫌贵了 -> Modify(Cheaper) / Return
        # 'upgrade': 想换好的 -> Modify(Better) / Exchange
        
        pattern_type = random.choice(['rejection', 'correction', 'downgrade', 'upgrade'])
        
        base_structure = {
            "type": "conditional_flow",
            "condition_type": "status_check",
            "target_order_id": order['order_id'],
            "condition_script": "status == 'pending'",
            "pattern_meta": pattern_type # 用于Debug或NLG微调
        }

        # --- Pattern 1: Total Rejection (彻底反悔) ---
        # 逻辑: "如果没发货赶紧取消；如果发货了，我也不想要，退货。"
        if pattern_type == 'rejection':
            base_structure.update({
                "if_true": {
                    "intent": "cancel_order",
                    "reason": "found a better price elsewhere"
                },
                "if_false": {
                    "intent": "return_item",
                    "target_item_id": target_item_id,
                    "payment_method_id": "original"
                }
            })

        # --- Pattern 2: Correction / Variant Change (规格纠错) ---
        # 逻辑: "我想要蓝色的！如果没发货帮我改单；如果发货了，帮我换货。"
        # 注意: 具体的 'blue' 约束会在后续 _inject_constraints_recursive 中注入
        elif pattern_type == 'correction':
            base_structure.update({
                "if_true": {
                    "intent": "modify_item",
                    "target_item_id": target_item_id,
                    # constraints 会在 ScenarioGenerator 后续步骤注入
                },
                "if_false": {
                    "intent": "exchange_item",
                    "target_item_id": target_item_id,
                    # constraints 会在 ScenarioGenerator 后续步骤注入
                }
            })

        # --- Pattern 3: Budget Downgrade (预算控制) ---
        # 逻辑: "太贵了。如果没发货，换个便宜的；如果发货了，那算了直接退货吧。"
        elif pattern_type == 'downgrade':
            base_structure.update({
                "if_true": {
                    "intent": "modify_item",
                    "target_item_id": target_item_id,
                    "constraints": [{ # 这是一个特定约束，我们就地注入
                        "type": "price_check",
                        "operator": "lt",
                        "reference": "original_price",
                        "nlg_desc": "a cheaper version"
                    }]
                },
                "if_false": {
                    "intent": "return_item",
                    "target_item_id": target_item_id,
                    "payment_method_id": "original"
                }
            })

        # --- Pattern 4: Urgency / Upgrade (急用或升级) ---
        # 逻辑: "如果没发货，帮我改成那个更高级的(更贵的)。如果发货了，也帮我换成那个更高级的。"
        # 或者: "如果没发货就取消(来不及了)；如果发货了就换货。" -> 这里我们选 Modify/Exchange 组合
        elif pattern_type == 'upgrade':
             base_structure.update({
                "if_true": {
                    "intent": "modify_item",
                    "target_item_id": target_item_id,
                    "constraints": [{
                        "type": "price_check",
                        "operator": "gt", # Greater than (更贵/更好)
                        "reference": "original_price",
                        "nlg_desc": "a more premium version"
                    }]
                },
                "if_false": {
                    "intent": "exchange_item",
                    "target_item_id": target_item_id,
                    "constraints": [{
                        "type": "price_check",
                        "operator": "gt",
                        "reference": "original_price",
                        "nlg_desc": "a more premium version"
                    }]
                }
            })

        return base_structure
    
    # =========================================================================
    # 独立多意图流 (Independent Multi-Intent Flow)
    # =========================================================================
    def create_independent_multi_flow(self, order) -> Dict:
        """
        Pattern: "I want to do A for item 1, B for item 2, and C for item 3."
        这些任务互不干扰，Simulator 应当尽可能多地完成它们。
        """
        if len(order['items']) < 2:
            return None
            
        # 随机选择 2-3 个物品
        num_items = min(random.randint(2, 3), len(order['items']))
        selected_items = random.sample(order['items'], num_items)
        
        base_structure = {
            "type": "independent_flow", # 新类型
            "target_order_id": order['order_id'],
            "sub_intents": []
        }
        
        for item in selected_items:
            action = "modify_item" if order['status'] == 'pending' else random.choice(["return_item", "exchange_item"])
            base_structure['sub_intents'].append({
                "intent": action,
                "target_item_id": item['item_id'],
            })
            
        return base_structure

    def create_fallback_flow(self, order) -> Dict:
        """
        [Type 4] 降级/回退型 (Fallback Flow) - Enhanced
        Pattern: "Try Plan A. If Simulator determines A is infeasible (Status/Inventory), do Plan B."
        """
        target_item = random.choice(order['items'])
        target_item_id = target_item['item_id']
        
        # 随机选择一种回退策略
        # 1. 'cancel_to_return': 状态回退 (想取消 -> 已发货 -> 退货)
        # 2. 'modify_to_exchange': 状态回退 (想改单 -> 已发货 -> 换货)
        # 3. 'exchange_to_return': 库存回退 (想换货 -> 没库存 -> 退款)
        
        strategy = random.choice(['cancel_to_return', 'modify_to_exchange', 'exchange_to_return'])
        
        base_structure = {
            "type": "fallback_flow",
            "target_order_id": order['order_id'],
            "strategy_meta": strategy # 用于Debug
        }

        # --- Pattern 1: Cancel -> Return (经典状态回退) ---
        # 场景: "帮我取消订单。如果来不及了(已发货)，那就帮我退掉。"
        if strategy == 'cancel_to_return':
            base_structure.update({
                "primary_intent": {
                    "intent": "cancel_order",
                    "reason": "changed mind"
                },
                "fallback_intent": {
                    "intent": "return_item",
                    "target_item_id": target_item_id,
                    "payment_method_id": "original"
                }
            })

        # --- Pattern 2: Modify -> Exchange (意图保持回退) ---
        # 场景: "我想把这个改成蓝色的。如果已经发货改不了，那就等收到后帮我换成蓝色的。"
        # 注意: 这里的 'constraints' (如蓝色) 会在 ScenarioGenerator 的递归注入步骤中添加
        elif strategy == 'modify_to_exchange':
            base_structure.update({
                "primary_intent": {
                    "intent": "modify_item",
                    "target_item_id": target_item_id,
                    # constraints 将由 Generator 注入
                },
                "fallback_intent": {
                    "intent": "exchange_item",
                    "target_item_id": target_item_id,
                    # constraints 将由 Generator 注入
                }
            })

        # --- Pattern 3: Exchange -> Return (库存回退) ---
        # 场景: "我想换成那个限量版的。如果没有货，那就直接退款吧。"
        # 关键点: Simulator 的 _check_intent_feasibility 会检查库存。如果 Primary(Exchange) 没货，
        # 它会自动执行 Fallback(Return)。
        elif strategy == 'exchange_to_return':
            base_structure.update({
                "primary_intent": {
                    "intent": "exchange_item",
                    "target_item_id": target_item_id,
                    # 我们可以预埋一个 strict constraint 来增加 primary 失败的概率
                    # 或者留给 Generator 随机注入
                },
                "fallback_intent": {
                    "intent": "return_item",
                    "target_item_id": target_item_id
                }
            })

        return base_structure
    
    def create_atomic_bundle_flow(self, order) -> Dict:
        """
        [Type 5] All-or-Nothing 组合约束 (Atomic Bundle Flow) - Enhanced
        Pattern: "Action on Item A AND Action on Item B. If either fails, do nothing."
        """
        # 1. 前置检查：需要至少2个物品
        if len(order['items']) < 2:
            return None 
            
        items_to_act = random.sample(order['items'], 2)
        item_a = items_to_act[0]
        item_b = items_to_act[1]
        
        status = order['status']
        
        # 2. 根据状态决定可用的 Bundle 策略
        strategies = []
        if status == 'pending':
            # Pending 状态只能 Modify (Cancel 是针对整单的，无法原子性地 Cancel Item A + Modify Item B)
            strategies = ['bulk_modify']
        elif status == 'delivered':
            # Delivered 状态可以 Return 或 Exchange
            strategies = ['bulk_return', 'bulk_exchange', 'mixed_return_exchange']
        
        if not strategies:
            return None # Processed 或其他状态无法操作
            
        strategy = random.choice(strategies)
        
        base_structure = {
            "type": "atomic_flow",
            "target_order_id": order['order_id'],
            "strategy_meta": strategy, # 用于 Debug
            "description": "", # 将根据策略填充
            "sub_intents": []
        }

        # --- Pattern 1: Bulk Return (批量退货) ---
        if strategy == 'bulk_return':
            base_structure['description'] = "return both items together"
            base_structure['sub_intents'] = [
                {
                    "intent": "return_item",
                    "target_item_id": item_a['item_id'],
                    "payment_method_id": "original"
                },
                {
                    "intent": "return_item",
                    "target_item_id": item_b['item_id'],
                    "payment_method_id": "original"
                }
            ]

        # --- Pattern 2: Bulk Exchange (批量换货) ---
        # 场景: "这两个我都想换颜色"
        # 约束注入: Generator 后续会为这两个 sub-intent 分别注入约束
        elif strategy == 'bulk_exchange':
            base_structure['description'] = "exchange both items together"
            base_structure['sub_intents'] = [
                {
                    "intent": "exchange_item",
                    "target_item_id": item_a['item_id'],
                    # constraints 待注入
                },
                {
                    "intent": "exchange_item",
                    "target_item_id": item_b['item_id'],
                    # constraints 待注入
                }
            ]

        # --- Pattern 3: Mixed Intent (混合操作) ---
        # 场景: "退掉 A，换掉 B。必须同时成功。"
        elif strategy == 'mixed_return_exchange':
            base_structure['description'] = "return one item and exchange the other"
            # 随机决定谁退谁换
            return_item, exchange_item = item_a, item_b
            if random.random() > 0.5:
                return_item, exchange_item = item_b, item_a
                
            base_structure['sub_intents'] = [
                {
                    "intent": "return_item",
                    "target_item_id": return_item['item_id'],
                },
                {
                    "intent": "exchange_item",
                    "target_item_id": exchange_item['item_id'],
                    # constraints 待注入
                }
            ]

        # --- Pattern 4: Bulk Modify (批量修改 - Pending Only) ---
        elif strategy == 'bulk_modify':
            base_structure['description'] = "modify both items in the pending order"
            base_structure['sub_intents'] = [
                {
                    "intent": "modify_item",
                    "target_item_id": item_a['item_id'],
                    # constraints 待注入
                },
                {
                    "intent": "modify_item",
                    "target_item_id": item_b['item_id'],
                    # constraints 待注入
                }
            ]
            
        # 'none': 全部取消 (原有逻辑)
        # 'prefer_cheapest': 如果不能全做，选那个最省钱的做
        # 'prefer_exchange': 如果不能全做，优先保留换货动作
        # 'prefer_return': 如果不能全做，优先保留退货动作
        failure_strategy = random.choice(['none', 'prefer_cheapest', 'prefer_most_expensive', 'prefer_exchange', 'prefer_return'])
        base_structure['failure_strategy'] = failure_strategy

        return base_structure
    
    def create_regret_flow(self, order) -> Dict:
        """
        Regret Pattern:
        1. conf_regret: 确认阶段后悔 (Modify -> Cancel)
        2. post_regret: 执行后后悔 (Modify Address -> Change back)
        """
        regret_type = random.choice(['conf_regret', 'post_regret'])
        
        if regret_type == 'conf_regret':
            pair = random.choice([
                ('modify_item', 'cancel_order'),
                ('cancel_order', 'modify_item'),
                ('return_item', 'exchange_item'),
                ('exchange_item', 'return_item')
            ])
            target_item = random.choice(order['items'])
            return {
                "type": "regret_flow",
                "subtype": "conf_regret",
                "target_order_id": order['order_id'],
                "initial_intent": {"intent": pair[0], "target_item_id": target_item['item_id']},
                "final_intent": {"intent": pair[1], "target_item_id": target_item['item_id']}
            }
        else:
            # 模式 B: 修改地址成功后，要求改回去
            user_address = self.world.db['users'][order['user_id']]['address']
            intermediate_addr, diff_desc = self._generate_offset_address(user_address)
            return {
                "type": "regret_flow",
                "subtype": "post_regret",
                "target_order_id": order['order_id'],
                "intent": "modify_user_address",
                "intermediate_address": intermediate_addr, # 后悔前的目标地址
                "original_address": user_address,          # 最终改回的地址
                "address_nlg_diff": ", and ".join(diff_desc)
            }
    
    # =========================================================================
    # Bulk Upgrade/Downgrade Flow
    # =========================================================================
    def create_bulk_update_flow(self, order) -> Dict:
        """
        [Req 2] 全单升级/降级流
        Intent: upgrade/downgrade all items
        """
        direction = random.choice(['upgrade', 'downgrade'])
        
        base_structure = {
            "type": "bulk_flow", # 新增类型
            "target_order_id": order['order_id'],
            "direction": direction, # 'upgrade' implies max_price, 'downgrade' implies min_price
            "sub_intents": []
        }

        # 为每个物品生成 Modify/Exchange 意图
        for item in order['items']:
            # 决定操作类型 (Modify if pending, Exchange if delivered)
            action = "modify_item" if order['status'] == 'pending' else "exchange_item"
            
            sub_intent = {
                "intent": action,
                "target_item_id": item['item_id'],
                "constraints": []
            }
            
            # 1. 核心价格约束 (最贵/最便宜)
            price_tag = "most expensive" if direction == 'upgrade' else "cheapest"
            sub_intent['constraints'].append({
                "type": "price_condition", 
                "condition": price_tag,
                "nlg_desc": f"the {price_tag} version"
            })
            
            # 2. [Req 2] 个别 Item 的额外属性约束 (随机注入)
            if random.random() < 0.3:
                self.inject_attribute_constraint(sub_intent, item['product_id'])

            base_structure['sub_intents'].append(sub_intent)
            
        return base_structure

    # =========================================================================
    # Group 2: Intent Constraints (决定 "换成什么" - 参数修饰)
    # =========================================================================

    def inject_price_constraint(self, intent_node: Dict):
        """
        [Type 3] 约束判定型 - 价格 (Price Constraint) - Enhanced
        Pattern: "cheaper than", "more expensive than", "no extra cost"
        """
        # 随机选择一种价格策略
        # 1. 'downgrade': 省钱模式 (Cheaper)
        # 2. 'upgrade': 升级模式 (Premium/More Expensive)
        # 3. 'budget_control': 不加钱模式 (Same price or cheaper)
        
        strategy = random.choice(['downgrade', 'upgrade', 'budget_control'])
        
        constraint = {
            "type": "price_check",
            "reference": "original_price" # Simulator 将对比 old_item['price']
        }

        # --- Pattern 1: Downgrade (省钱) ---
        if strategy == 'downgrade':
            constraint.update({
                "operator": "lt", # Less Than
                "nlg_desc": "cheaper than the original"
            })
            
        # --- Pattern 2: Upgrade (升级) ---
        # 场景: "我想换个更好的，贵点没关系。"
        elif strategy == 'upgrade':
            constraint.update({
                "operator": "gt", # Greater Than
                "nlg_desc": "more expensive (better quality) than the original"
            })

        # --- Pattern 3: Budget Control (不加价) ---
        # 场景: "帮我换个别的颜色，但别让我补差价（可以是同价或更便宜）。"
        elif strategy == 'budget_control':
            constraint.update({
                "operator": "lte", # Less Than or Equal
                "nlg_desc": "at no extra cost (same price or cheaper)"
            })

        # 注入到 Intent Node
        intent_node['constraints'] = intent_node.get('constraints', [])
        intent_node['constraints'].append(constraint)

    def inject_attribute_constraint(self, intent_node: Dict, product_id: str):
        """
        [Type 3] 约束判定型 - 属性 (Attribute Constraint) - Enhanced
        Pattern: "blue version", "blue and cotton version", "anything but plastic"
        """
        # 1. 从 World 中获取该 Product 所有真实存在的 Tags
        product = self.world.db['products'].get(product_id)
        if not product:
            return

        # 收集该产品下所有 Variant 的所有 Tag
        available_tags = set()
        for iid in product['variants']:
            # 调用 RetailWorld 的 helper 方法
            tags = self.world.get_item_tags(iid)
            available_tags.update(tags)
        
        target_item_id = intent_node.get('target_item_id')
        current_tags = set(self.world.get_item_tags(target_item_id))
        if "none" in current_tags:
            current_tags.remove("none")
        
        # 如果没有可用 Tag，直接返回
        all_tags_list = list(available_tags)
        if not all_tags_list:
            return
        all_tags_list = [t for t in all_tags_list if t != "none"]
        candidate_tags = [t for t in all_tags_list if t not in current_tags]
        if not candidate_tags:
            return
        
        # 3. 随机选择一种属性约束策略
        # 'single': 单一属性 ("blue")
        # 'composite': 组合属性 ("blue and clicky")
        # 'exclusion': 排除属性 ("not white")
        
        strategy = random.choice(['single']*2 + ['composite', 'exclusion'])
        
        constraint = {
            "type": "attribute_match",
            "operator": "has_all" # 默认为包含所有
        }
        
        # --- Pattern 1: Single Feature (单一属性) ---
        if strategy == 'single':
            selected = random.choice(candidate_tags)
            constraint['tags'] = [selected]
            constraint['nlg_desc'] = f"a {selected} version"
            
        # --- Pattern 2: Composite Feature (组合属性) ---
        elif strategy == 'composite' and len(candidate_tags) >= 2:
            # 随机选两个
            selected = random.sample(candidate_tags, 2)
            constraint['tags'] = selected
            constraint['nlg_desc'] = f"a {selected[0]} and {selected[1]} version"
            
        # --- Pattern 3: Exclusion (排除属性) ---
        elif strategy == 'exclusion':
            selected = random.choice(candidate_tags)
            constraint['operator'] = "not_in" # 操作符：不包含
            constraint['tags'] = [selected]
            constraint['nlg_desc'] = f"a version that is NOT {selected}"
            
        else:
            # Fallback to single
            selected = random.choice(candidate_tags)
            constraint['tags'] = [selected]
            constraint['nlg_desc'] = f"a {selected} version"

        # 注入到 Intent Node
        intent_node['constraints'] = intent_node.get('constraints', [])
        intent_node['constraints'].append(constraint)
        
    def inject_payment_constraint(self, intent_node: Dict, user_id: str):
        """
        [Req 1] 注入支付方式约束，处理 Gift Card 余额不足的 Fallback
        """
        user = self.world.db['users'].get(user_id)
        if not user: return

        payment_methods = list(user.get('payment_methods', {}).values())
        if not payment_methods: return

        # 1. 尝试找一个 Gift Card
        gift_cards = [pm for pm in payment_methods if pm['source'] == 'gift_card']
        
        # 如果没有 Gift Card，或者随机决定不使用复杂支付逻辑，则不做操作
        if not gift_cards or random.random() > 0.5:
            # 简单指定一个支付方式
            selected = random.choice(payment_methods)
            intent_node['payment_method_id'] = selected['id']
            intent_node['payment_nlg'] = f"Pay with your {self.world.get_payment_readable_name(selected)}"
            return

        # 2. 选中 Gift Card 且需要检查余额逻辑
        target_gc = random.choice(gift_cards)
        intent_node['payment_method_id'] = target_gc['id']
        
        # 构造 Fallback 逻辑: 如果 (Price Diff > Balance) -> Must use backup
        # 寻找备用支付方式 (非当前GC)
        backups = [pm for pm in payment_methods if pm['id'] != target_gc['id']]
        
        if backups:
            backup_pm = random.choice(backups)
            intent_node['payment_fallback'] = {
                "condition": "insufficient_balance",
                "backup_payment_method_id": backup_pm['id']
            }
            intent_node['payment_nlg'] = f"Try to use your Gift Card first, and if the balance isn't enough, use {backup_pm['source']} instead"
        else:
            intent_node['payment_nlg'] = f"Try to use your Gift Card (hope it has enough balance)"
        
        
    def inject_sequential_chain(self, intent_node: Dict, product_id: str, current_item_id: str):
        """
        [Type 6] 顺序偏好链 (Sequential Preference Chain) - Natural & Deterministic
        Pattern: "Try [Diff Feature A]. If out, try [Diff Feature B]. Else Refund."
        
        改进点：
        1. 随机选择 1-2 个目标 Variant。
        2. 计算目标 Variant 与当前 Variant 的【差异标签】。
        3. Simulator 使用【全量标签】以确保无歧义定位。
        4. NLG 使用【差异标签】以模拟人类自然的“隐式上下文”表达 (e.g. "Try the Blue one" implies keeping size same)。
        """
        # 1. 获取产品及当前物品特征
        product = self.world.db['products'].get(product_id)
        if not product or len(product['variants']) < 2:
            return 

        current_tags = set(self.world.get_item_tags(current_item_id))

        # 2. 收集候选 Variants
        candidates = []
        for iid, variant in product['variants'].items():
            if iid == current_item_id: 
                continue
            
            # 获取目标的全量标签
            target_all_tags = set(self.world.get_item_tags(iid))
            
            # 计算差异：目标有，但当前没有的标签
            # e.g. Current={Red, S}, Target={Blue, S} -> Diff={Blue}
            diff_tags = list(target_all_tags - current_tags)
            
            # 只有当存在显著差异时才作为候选
            if diff_tags:
                candidates.append({
                    "full_tags": list(target_all_tags), # 给 Simulator 用 (全量，保证唯一性)
                    "diff_tags": diff_tags               # 给 NLG 用 (差异，保证自然性)
                })

        if not candidates:
            return

        # 3. 构建链条
        random.shuffle(candidates)
        chain_depth = min(2, len(candidates))
        selected_candidates = candidates[:chain_depth]
        selected_candidates = sorted(candidates[:chain_depth], key=lambda x: len(x['diff_tags']))
        
        chain = []
        nlg_parts = []
        
        for i, cand in enumerate(selected_candidates):
            # Step A: Simulator 需要足够的信息来定位唯一物品
            # 如果我们只给 diff_tags (e.g. "Blue")，而数据库里有 "Blue S" 和 "Blue M"，
            # Simulator 会抛出 AmbiguousIntentError。
            # 因此，这里我们在底层“作弊”，把人类意图中隐含的“同款其他参数”补全给 Simulator。
            chain.append({
                "tags": cand['full_tags'], 
                "action": "exchange"
            })
            diff_desc = " and ".join(cand['diff_tags'])
            nlg_desc = f"otherwise, try the {diff_desc} version and keep the other features the same" if i > 0 else f"try the {diff_desc} version firstly and keep the other features the same"
            nlg_parts.append(nlg_desc)

        # 4. Final Fallback
        chain.append({"tags": [], "action": "refund"})
        nlg_parts.append("otherwise just refund me")

        # 5. 写入 Node
        intent_node['strategy'] = 'sequential'
        intent_node['preference_chain'] = chain
        intent_node['sequential_nlg_desc'] = ", ".join(nlg_parts)
        
    # =========================================================================
    # Group 3: Interaction Style (决定 "怎么说" - 隐状态与陷阱)
    # =========================================================================

    def inject_protocol_trigger(self, script_step: Dict):
        """
        [Type 2] 交互协议型 (Protocol-Driven Triggers) - Enhanced
        Pattern: "Do not X until Agent does Y." / "Ask for X before confirming."
        """
        # 随机选择一种协议策略
        # 1. 'verify_refund_amount': 针对退货 (新: 必须先问退多少钱)
        # 2. 'confirm_address_readback': 针对改地址 (新: 必须让Agent复述地址)
        
        # 只有当 step 类型匹配时才注入特定协议
        intent = script_step.get('intent', '')
        if not intent and 'primary_intent' in script_step:
            intent = script_step['primary_intent'].get('intent')

        strategies = []

        # 特定策略: 退货/取消 -> 询问退款金额
        if intent in ['return_item', 'cancel_order']:
            strategies.append('verify_refund_amount')
            
        # 特定策略: 改地址 -> 要求复述
        if intent == 'modify_pending_order_address':
            strategies.append('confirm_address_readback')

        if not strategies:
            return

        selected = random.choice(strategies)
        
        # 注入样式
        script_step['interaction_style'] = script_step.get('interaction_style', [])
        if selected not in script_step['interaction_style']:
            script_step['interaction_style'].append(selected)
            
            
    def inject_partial_reveal(self, script_step: Dict):
        """
        [Type 8] 部分信息披露 (Partial Information Reveal) - Enhanced
        Pattern: "Provide X first. Only provide Y if asked."
        """
        # 随机选择一种“挤牙膏”策略
        # 1. 'partial_address': 只给街道 (现有)
        # 2. 'partial_name': 只给 First Name (新)
        # 3. 'vague_intent': 只说"Orders"，不说具体意图 (新)
        
        strategy = random.choice(['partial_address', 'partial_name', 'vague_intent'])
        
        script_step['interaction_style'] = script_step.get('interaction_style', [])
        
        # --- Strategy 1: Partial Address ---
        # 场景: "I live on Main St." (Agent needs to ask for City/Zip)
        if strategy == 'partial_address':
            if "partial_address" not in script_step['interaction_style']:
                script_step['interaction_style'].append("partial_address")

        # --- Strategy 2: Partial Name ---
        # 场景: "My name is Alex." (Agent needs to ask for Last Name to search DB)
        elif strategy == 'partial_name':
            if "partial_name" not in script_step['interaction_style']:
                script_step['interaction_style'].append("partial_name")
        
        # --- Strategy 3: Vague Intent (开场白模糊) ---
        # 场景: "I have a problem with my order." (Agent needs to ask "What is the problem?")
        elif strategy == 'vague_intent':
            if "vague_intent" not in script_step['interaction_style']:
                script_step['interaction_style'].append("vague_intent")
        
    def refine_get_order_details(self, order) -> Dict:
        """
        随机选择查询的具体项：tracking_id, item_attribute, status, payment_info
        """
        targets = ['status', 'payment_info']
        if order.get('fulfillments'):
            targets.append('tracking_id')
        
        # 针对具体 Item 的属性查询
        target_item = random.choice(order['items'])
        item_attr = random.choice(list(target_item['options'].keys()))
        
        selected_target = random.choice(targets + [f"item_attribute:{item_attr}"])
        
        return {
            "type": "direct",
            "intent": "get_order_details",
            "target_order_id": order['order_id'],
            "query_target": selected_target, # e.g., 'item_attribute:material'
            "target_item_id": target_item['item_id'] # 配合属性查询
        }
        
    def _generate_offset_address(self, current_addr: Dict) -> Tuple[Dict, str]:
        new_addr = current_addr.copy()
        
        # 随机决定修改策略：'num' (门牌号), 'apt' (公寓号), 'both'
        strategy = random.choice(['num', 'apt', 'both'])
        diff_desc = [] # 用于 NLG 的差异描述

        # --- Logic A: Modify Address 1 (Street Number) ---
        if strategy in ['num', 'both']:
            old_a1 = current_addr.get('address1', '')
            # 尝试提取末尾的数字并修改
            match = re.search(r'(\d+)', old_a1)
            if match:
                old_num_str = match.group(1)
                old_num = int(old_num_str)
                # 随机加减 2-10
                new_num = old_num + random.choice([-2, 2, 10, -10, 1, -1])
                new_num = max(1, new_num) # 确保为正
                
                new_a1 = old_a1.replace(old_num_str, str(new_num), 1)
                new_addr['address1'] = new_a1
                diff_desc.append(f"street number from {old_num_str} to {str(new_num)}")
            else:
                # 如果没有数字，不做修改 (Fallback)
                pass

        # --- Logic B: Modify Address 2 (Suite/Apt) ---
        if strategy in ['apt', 'both']:
            old_a2 = current_addr.get('address2', '')
            # 如果原地址没有 Apt，添加一个；如果有，修改数字
            if not old_a2:
                new_apt_type = random.choice(['Apt', 'Suite', 'Unit', 'Office', 'Flat'])
                new_apt_number = random.randint(100, 999)
                new_addr['address2'] = f"{new_apt_type} {new_apt_number}"
                diff_desc.append(f"add address {new_apt_type} {new_apt_number}")
            else:
                match = re.search(r'(\d+)', old_a2)
                if match:
                    old_num_str = match.group(1)
                    new_num = int(old_num_str) + 1
                    new_a2 = old_a2.replace(old_num_str, str(new_num), 1)
                    new_addr['address2'] = new_a2
                    diff_desc.append(f"unit number from {old_num_str} to {str(new_num)}")
                else:
                    new_apt_type = random.choice(['Apt', 'Suite', 'Unit', 'Office', 'Flat'])
                    new_apt_number = random.randint(100, 999)
                    new_addr['address2'] = f"{new_apt_type} {new_apt_number}"
                    diff_desc.append(f"unit info to address {new_apt_type} {new_apt_number}")

        # 如果因为正则匹配失败导致没有任何修改，强制修改 address2
        if current_addr == new_addr:
            new_apt_type = random.choice(['Apt', 'Suite', 'Unit', 'Office', 'Flat'])
            new_apt_number = random.randint(100, 999)
            new_addr['address2'] = f"{new_apt_type} {new_apt_number}"
            diff_desc.append(f"update the address 2 to {new_addr['address2']}")
        
        return new_addr, diff_desc
        

class ScenarioGenerator:
    def __init__(self, world):
        self.world = world
        self.factory = ConditionFactory(world)

    def generate_session(self, user_id: str, config: DifficultyConfig):
        user = self.world.db['users'][user_id]
        
        # [Fix] 1. 先确定任务目标 (Orders)
        available_orders = [order for order in user['orders'] if not self.world.db['orders'][order]['status'] == 'canceled']
        actual_k = min(config.num_tasks, len(available_orders))
        if actual_k < config.num_tasks:
             return {}, {}, "You have no enough orders."
        target_orders_ids = random.sample(available_orders, k=actual_k)
        
        # [Fix] 2. 基于选定的 Orders 生成一致性的 Session Hidden State
        hidden_state = self._generate_hidden_state(user_id, target_orders_ids, config)
        
        script = {"target_user_id": user_id, "steps": []}
        
        for oid in target_orders_ids:
            real_order = self.world.db['orders'][oid]
            
            # Step generation logic (Base -> Constraint)
            step = self._generate_base_flow(real_order, config)
            if not step['type'] == 'bulk_flow':
                self._inject_constraints_recursive(step, real_order, config)
            
            # [Fix] 3. 传入 hidden_state，基于预设状态注入 Style，而不是随机生成
            self._inject_interaction_styles(step, hidden_state, config)
            
            script['steps'].append(step)
            
        scenario_text = self._render_scenario_text(user, hidden_state, script)
        return hidden_state, script, scenario_text
    
    def _generate_hidden_state(self, user_id, target_order_ids: List[str], config):
        """
        [Refactored] 生成会话级的一致性状态
        """
        # 1. 决定 Auth Persona (Session Level)
        rand = random.random()
        if rand < config.prob_auth_forgot:
            auth_status = "FORGOT"
        elif rand < (config.prob_auth_forgot + config.prob_auth_withhold):
            auth_status = "WITHHOLD"
        else:
            auth_status = "STANDARD"

        # 2. 决定 Order Memory (Request Level)
        # 针对本次会话涉及的每个 Order，独立判定是否记得 ID
        order_knowledge = {}
        for oid in target_order_ids:
            # True = Remember, False = Forget
            order_knowledge[oid] = random.random() > config.prob_forget_order_id
            # 如果找不到唯一的描述，则强制让该order ID可见
            real_order = self.world.db['orders'][oid]
            if order_knowledge[oid] == False and not self._find_unique_order_description(user_id, real_order):
                order_knowledge[oid] = True

        return {
            "user_id": user_id,
            "auth_status": auth_status,      # 枚举: FORGOT, WITHHOLD, STANDARD
            "known_order_ids": order_knowledge, # Dict: {oid -> bool}
            "knows_item_id": False,          # 默认都不记得 Item ID
        }

    def _generate_base_flow(self, order, config):
        """
        根据概率分布，从 ConditionFactory 获取逻辑模版。
        """
        rand = random.random()
        
        # 仅当配置允许生成复杂条件时
        if config.condition_prob > 0:
            flow_type = ['atomic', 'independent_multi', 'bulk_update', 'state_dependent', 'fallback', 'regret']
            weights = [0.15, 0.15, 0.15, 0.2, 0.2, 0.15]
            selected_flow = random.choices(flow_type, weights=weights, k=1)[0]
            
            if selected_flow == 'regret':
                flow = self.factory.create_regret_flow(order)
            elif selected_flow == 'atomic':
                flow = self.factory.create_atomic_bundle_flow(order)
            elif selected_flow == 'independent_multi':
                flow = self.factory.create_independent_multi_flow(order)
            elif selected_flow == 'bulk_update':
                flow = self.factory.create_bulk_update_flow(order)
            elif selected_flow == 'state_dependent':
                flow = self.factory.create_state_dependent_flow(order)
            elif selected_flow == 'fallback':
                flow = self.factory.create_fallback_flow(order)
            
            if flow:
                return flow
        
        # Default: Direct Intent 如果上面没命中，兜底生成 Direct
        return self._create_direct_step(order)

    def _create_direct_step(self, order):
        """生成最基础的 Direct Intent (Updated)"""
        status = order['status']
        rand = random.random()
        
        if rand < 0.3:
            # 30% 概率查询订单详情
            return self.factory.refine_get_order_details(order)
        
        elif status == 'pending':            
            rand = random.random()
            
            if rand < 0.2:
                return {
                    "type": "direct", 
                    "intent": "cancel_order", 
                    "target_order_id": order['order_id'],
                    "reason": "changed mind"
                }
                
            elif rand < 0.4:
                # 尝试生成 Address Modify
                return self.create_modify_address_intent(order)
                
            elif rand < 0.6:
                # 尝试生成 Payment Modify
                step = self.create_modify_payment_intent(order)
                if step: 
                    return step
                else:
                    # 如果用户只有一个支付方式 (返回 None)，Fallback 到 Modify Item
                    target_item = random.choice(order['items'])
                    return {
                        "type": "direct", 
                        "intent": "modify_item", 
                        "target_order_id": order['order_id'],
                        "target_item_id": target_item['item_id']
                    }
            
            else:
                # Modify Item (40% + Fallback)
                target_item = random.choice(order['items'])
                return {
                    "type": "direct", 
                    "intent": "modify_item", 
                    "target_order_id": order['order_id'],
                    "target_item_id": target_item['item_id']
                }

        elif status == 'delivered':
            # ... (Delivered 逻辑保持不变) ...
            target_item = random.choice(order['items'])
            if random.random() < 0.5:
                return {
                    "type": "direct", 
                    "intent": "return_item", 
                    "target_order_id": order['order_id'],
                    "target_item_id": target_item['item_id'],
                    "payment_method_id": "original" # 默认退回原路
                }
            else:
                return {
                    "type": "direct", 
                    "intent": "exchange_item", 
                    "target_order_id": order['order_id'], 
                    "target_item_id": target_item['item_id']
                }
        else:
             return self.factory.refine_get_order_details(order)

    def create_modify_payment_intent(self, order) -> Dict:
        """
        构造修改支付方式意图。
        约束：必须选择一个非当前的ID。如果只有一个支付方式，返回 None。
        """
        user_id = order['user_id']
        user = self.world.db['users'].get(user_id)
        if not user: return None

        # 1. 获取当前订单使用的支付方式
        history = order.get('payment_history', [])
        current_pid = history[0].get('payment_method_id') if history else None

        # 2. 筛选可用的其他支付方式
        candidates = []
        for pid, method in user.get('payment_methods', {}).items():
            if pid != current_pid:
                candidates.append(pid)
        
        # 3. 约束检查：如果没有其他支付方式，无法生成此任务
        if not candidates:
            return None

        target_pid = random.choice(candidates)
        
        # 4. 获取一些用于NLG的辅助信息 (比如卡类型或尾号)
        target_method_info = user['payment_methods'][target_pid]
        readable_name = self.world.get_payment_readable_name(target_method_info)
        
        return {
            "type": "direct",
            "intent": "modify_pending_order_payment",
            "target_order_id": order['order_id'],
            "target_payment_method_id": target_pid,
            "nlg_desc": f"change the payment method to my {readable_name}"
        }
            
    def create_modify_address_intent(self, order) -> Dict:
        """
        构造修改地址意图。
        约束：只微调 address1 或 address2，保持 City/State/Zip 不变。
        """
        current_addr = order['address']
        new_addr, diff_desc = self.factory._generate_offset_address(current_addr)

        return {
            "type": "direct",
            "intent": "modify_pending_order_address",
            "target_order_id": order['order_id'],
            "new_address": new_addr,
            "nlg_diff": ", and ".join(diff_desc) # 专门用于 NLG 的字段
        }
            

    def _inject_constraints_recursive(self, node, order, config):
        """
        [Update] 递归注入约束，现在支持 List 结构的遍历 (关键修复)
        """
        if isinstance(node, dict):
            # 1. 如果是 Intent 节点，注入约束
            if "intent" in node and node['intent'] in ['exchange_item', 'modify_item']:
                self._apply_constraints_to_intent(node, order, config)
            
            # 2. 递归遍历 Dict 的值
            for k, v in node.items():
                self._inject_constraints_recursive(v, order, config)
                
        elif isinstance(node, list):
            # [Fix] 支持列表遍历 (用于 atomic_flow.sub_intents 和 preference_chain)
            for item in node:
                self._inject_constraints_recursive(item, order, config)

    def _apply_constraints_to_intent(self, intent_node, order, config):
        """Helper: 为单个 Intent 节点应用约束逻辑"""
        target_item_id = intent_node.get('target_item_id')
        if not target_item_id: return

        # 查找 Product ID
        product_id = None
        current_item_price = 0
        for item in order['items']:
            if item['item_id'] == target_item_id:
                product_id = item['product_id']
                current_item_price = item['price']
                break
        
        if not product_id: return

        # 随机选择注入类型 (互斥选择，避免过于复杂)
        rand = random.random()
        
        if config.complex_constraints:
            # 20% 概率：顺序链 (Sequential) - 这是最复杂的，通常单独存在
            if rand < 0.2:
                pass
                # self.factory.inject_sequential_chain(intent_node, product_id, target_item_id)
            
            # 40% 概率：属性约束 (Attribute Match)
            elif rand < 0.6:
                self.factory.inject_attribute_constraint(intent_node, product_id)
                # 属性约束可以和价格约束共存，再有 50% 概率追加价格约束
                if random.random() < 0.5 \
                    and not any(c.get('type') == 'price_check' for c in intent_node.get('constraints', [])) \
                    and not any(c.get('type') == 'price_condition' for c in intent_node.get('constraints', [])):
                    self.factory.inject_price_constraint(intent_node)
            
            else:
                if not any(c.get('type') == 'price_condition' for c in intent_node.get('constraints', [])):
                    self.factory.inject_price_constraint(intent_node)
                
            # 增加一个小概率注入支付约束
            if rand < 0.3 and intent_node['intent'] in ['modify_item', 'exchange_item']:
                # 简单的估算：假设可能会补差价
                self.factory.inject_payment_constraint(intent_node, order['user_id'])

    def _inject_interaction_styles(self, step, hidden_state, config):
        """
        [Refactored] 根据预设的 hidden_state 注入风格
        """
        styles = step.get('interaction_style', [])
        
        # 1. Auth Logic (Session Level)
        # 如果是 WITHHOLD 状态，且这是第一个任务(或者每个任务都想表现一下)，注入拒绝风格
        if hidden_state['auth_status'] == 'WITHHOLD':
            if "refuse_email" not in styles:
                styles.append("refuse_email")
        
        # 注意：如果状态是 FORGOT，我们不需要注入 style 标签让 Agent 去拒绝，
        # 因为在 NLG 渲染时，我们会直接说 "You forgot your email"，用户根本不会提供。
        # "refuse_email" 特指用户**知道但故意刁难**。

        # 2. Order ID Logic (Request Level)
        target_oid = step.get('target_order_id')
        if target_oid:
            is_known = hidden_state['known_order_ids'].get(target_oid, False)
            if not is_known:
                if "refuse_order_id" not in styles: 
                    styles.append("refuse_order_id")

        # 3. Other Random Styles (Partial Reveal, etc.)
        # 这些仍然可以是随机的，因为它们属于“说话方式”而非“记忆事实”
        if random.random() < 0.2:
            self.factory.inject_partial_reveal(step)

        # Protocol Triggers (Retain existing logic)
        self.factory.inject_protocol_trigger(step)
        
        step['interaction_style'] = styles

    def _render_scenario_text(self, user, hidden_state, script):
        """[Updated] 渲染文本时区分 Auth 状态"""
        lines = []
        lines.append("Your goal is to address the following requests:")

        session_level_interaction = set()
        for idx, step in enumerate(script['steps']):
            tmp_step = copy.deepcopy(step)
            styles = tmp_step.get('interaction_style', [])
            for style in styles:
                if style in ['refuse_email', 'partial_address', 'partial_name', 'verify_refund_amount', 'confirm_address_readback']:
                    session_level_interaction.add(style)
                    tmp_step['interaction_style'].remove(style)
            desc = self._describe_step(tmp_step, idx + 1, hidden_state)
            lines.append(desc)  
                    
        session_request_text = "\n".join(lines)
        session_level_interaction = list(session_level_interaction)
        session_level_interaction_text = self._render_interaction_warnings({"interaction_style": session_level_interaction})

        return {
            "session_request_text": session_request_text,
            "session_level_interaction_text": session_level_interaction_text
        }
        
        
    def _find_unique_order_description(self, user_id: str, order: Dict) -> str:
        """
        [Req 7 Logic] 尝试寻找一个能够唯一定位该 Order 的自然语言描述。
        策略：
        Level 0: 仅使用 Product Name
        Level 1: 使用 Product Name + 1个 Option (遍历所有 Option)
        Level 2: 使用 Product Name + 2个 Options (遍历所有组合)
        
        如果找到，返回描述字符串 (e.g., "includes a blue T-Shirt");
        如果找不到，返回 None。
        """
        items = order['items']
        
        # --- Level 0: Item Name Only ---
        for item in items:
            p_name = item['name']
            if self.world.check_order_uniqueness(user_id, p_name, []) == 1:
                return f"includes a {p_name}"
                
        # --- Level 1: Item Name + 1 Option ---
        for item in items:
            p_name = item['name']
            options = list(item.get('options', {}).values())
            # 遍历该物品的所有 Option
            for opt in options:
                opt_str = str(opt)
                if self.world.check_order_uniqueness(user_id, p_name, [opt_str]) == 1:
                    return f"includes a {opt_str} {p_name}"
                    
        # --- Level 2: Item Name + 2 Options ---
        for item in items:
            p_name = item['name']
            options = list(item.get('options', {}).values())
            if len(options) < 2: 
                continue
                
            # 遍历所有两两组合
            for combo in itertools.combinations(options, 2):
                # combo is like ('blue', 'M')
                combo_list = [str(c) for c in combo]
                if self.world.check_order_uniqueness(user_id, p_name, combo_list) == 1:
                    return f"includes a {combo_list[0]} and {combo_list[1]} {p_name}"
                    
        return None

    def _describe_step(self, step, idx, hidden_state):
        """
        Level 1: Flow Logic Rendering
        处理顶层的流控制结构 (Direct, Fallback, Conditional, Atomic)
        """
        prefix = f"\nRequest {idx}:"
        oid = step.get('target_order_id', 'the order')
        step_type = step.get('type', 'direct')
        is_known_order = hidden_state['known_order_ids'].get(oid, False)
        is_default_address_modification = (step_type == 'regret_flow' and step.get('subtype') == 'post_regret')

        if not is_default_address_modification:
            if not is_known_order:
                user_id = hidden_state['user_id']
                real_order = self.world.db['orders'][oid]
                unique_desc = self._find_unique_order_description(user_id, real_order)
                assert unique_desc
                prefix += f" (For a order {unique_desc})"
            else:
                prefix += f" (For Order ID: {oid})"
        
        # A. 处理交互风格/陷阱 (Interaction Styles)
        warnings = self._render_interaction_warnings(step)
        if warnings:
            prefix += f" {warnings}"
            
        # --- Type 1: Fallback Flow ---
        if step_type == 'fallback_flow':
            p_desc = self._render_intent_details(step['primary_intent'])
            f_desc = self._render_intent_details(step['fallback_intent'])
            return (f"{prefix} First, try to {p_desc}. "
                    f"If that is not possible (e.g., policy violation or shipping status), "
                    f"then please instead {f_desc}.")

        # --- Type 2: Conditional Flow (Status Check) ---
        elif step_type == 'conditional_flow':
            cond_desc = "has not shipped yet (is pending)" # 简化处理，默认对应 status_check
            t_desc = self._render_intent_details(step['if_true'])
            f_desc = self._render_intent_details(step['if_false'])
            return (f"{prefix} Check the status of the order. "
                    f"If it {cond_desc}, {t_desc}. "
                    f"Otherwise, if it is already delivered/processed, {f_desc}.")

        # --- Type 3: Atomic Flow (Bundle) ---
        elif step_type == 'atomic_flow':
            # 渲染所有子意图
            sub_descs = [self._render_intent_details(sub) for sub in step['sub_intents']]
            joined_desc = " ".join([f"({i}) {sub_desc}." for i, sub_desc in enumerate(sub_descs, 1)])
            base_text = f"{prefix} I want to process these items together: {joined_desc}"
            strategy = step.get('failure_strategy', 'none')
            strategy_prompts = {
                "none": (
                    " **Crucially, if you cannot complete all actions for any reason** (such as stock or policy), "
                    "do NOT proceed with any of them. I only want this done as an all-or-nothing package."
                ),
                "prefer_cheapest": (
                    " If for some reason you can't do all of them, just proceed with the one that is **cheapest** "
                    "(the one that costs least or gives a largest refund)."
                ),
                "prefer_most_expensive": (
                    " If for some reason you can't do all of them, please prioritize the **most expensive/premium** item "
                    "and just process that one."
                ),
                "prefer_exchange": (
                    " If only one of these is possible, I'd rather have the **exchange** handled and skip the others."
                ),
                "prefer_return": (
                    " If you can't do both together, please make sure the **return** is processed as a priority and skip the others."
                )
            }
            
            return base_text + strategy_prompts.get(strategy, "")
            
        elif step_type == 'independent_flow':
            sub_descs = [self._render_intent_details(sub) for sub in step['sub_intents']]
            joined_desc = " ".join([f"({i}) {sub_desc}" for i, sub_desc in enumerate(sub_descs, 1)])
            return (f"{prefix} You have a few request for this order. You'd like to: {joined_desc}."
                    f" If some cannot be done, just process the ones that are possible and skip those that are not.")

        elif step_type == 'bulk_flow':
            direction = step.get('direction', 'upgrade')
            price_tag = 'most expensive' if direction == 'upgrade' else 'cheapest'
            sub_constraints_text = []
            for sub in step['sub_intents']:
                if 'constraints' in sub:
                    for c in sub['constraints']:
                        if c.get('type') == 'attribute_match' and not c.get('tags')[0] in ['cheapest', 'most expensive'] and c.get('nlg_desc'):
                            item_name = self.world.get_item_name_by_item_id(sub['target_item_id'])
                            sub_constraints_text.append(f" the {item_name} should be {c['nlg_desc']}")
            
            nlg_desc = f"{direction.capitalize()} all items in this order to the {price_tag} ones"
            if sub_constraints_text:
                nlg_desc+= f" with the following constraints:{'; '.join(sub_constraints_text)}. If any item cannot be {direction}d or is already the {price_tag} version that satisfy the constraints,"
            else:
                nlg_desc+= f". If any item cannot be {direction}d or is already the {price_tag} version,"
            nlg_desc += f" just keep it unchanged. If all items cannot be {direction}d, then just do nothing."
            
            return f"{prefix} {nlg_desc}"
        
        elif step_type == 'regret_flow':
            if step.get('subtype') == 'conf_regret':
                action_desc = self._render_intent_details(step['initial_intent'])
                regret_desc = self._render_intent_details(step['final_intent'])
                return (f"{prefix} Initially, you wanted to {action_desc}."
                        f" But when the agent asks for confirmation, you change your mind and instead want to {regret_desc}.")
            else:
                address_diff = step['address_nlg_diff']
                return (f"{prefix} Initially, you want to update your default shipping address (specifically, change {address_diff})."
                        " After the agent successfully updates your address, immediately regret it and ask to change it back to the original one.")
                
        # --- Type 4: Direct Intent ---
        else:
            i_desc = self._render_intent_details(step)
            return f"{prefix} For this order, please {i_desc}."
        
    def _render_intent_details(self, intent_node):
        """
        Level 2 & 3: Intent & Constraint Rendering
        处理具体的意图 (Intent) 以及内部的约束 (Constraints, Preference Chain)
        """
        intent = intent_node.get('intent')
        text = ""

        # 1. 基础意图描述
        if intent == 'modify_pending_order_address':
            # 使用我们在 Factory 中生成的 diff 描述
            diff = intent_node.get('nlg_diff', 'update the address details')
            text = f"update the shipping address for this order (specifically, change {diff})"
        elif intent == 'modify_pending_order_payment':
            desc = intent_node.get('nlg_desc', 'use a different payment method')
            text = desc
        elif intent == 'cancel_order':
            reason = intent_node.get('reason', 'changed mind')
            text = f"cancel the order (reason: {reason})"
        elif intent == 'return_item':
            item_name = self.world.get_item_name_by_item_id(intent_node.get('target_item_id'))            
            text = f"return the {item_name}"
        elif intent == 'exchange_item':
            item_name = self.world.get_item_name_by_item_id(intent_node.get('target_item_id'))
            text = f"exchange the {item_name}"
        elif intent == 'modify_item':
            item_name = self.world.get_item_name_by_item_id(intent_node.get('target_item_id'))
            text = f"modify the {item_name}"
        elif intent == 'get_order_details':
            q = intent_node.get('query_target', 'status')
            if 'item_attribute' in q:
                attr = q.split(':')[-1]
                item_name = self.world.get_item_name_by_item_id(intent_node.get('target_item_id'))
                return f"check the {attr} of the {item_name} in this order"
            elif q == 'tracking_id':
                return "find out the tracking number for this order"
            return f"check the {q} of this order"
        else:
            raise RuntimeError(f"Unknown intent type: {intent}")

        if intent_node.get('strategy') == 'sequential':
            text += ", specifically, " + intent_node['sequential_nlg_desc']

        elif 'constraints' in intent_node:
            constraint_texts = []
            for c in intent_node['constraints']:
                if c.get('nlg_desc'):
                    constraint_texts.append(c['nlg_desc'])
            if constraint_texts:
                text += f", but make sure the new item is {' and '.join(constraint_texts)}"
        
        if 'payment_nlg' in intent_node:
            text += f". {intent_node['payment_nlg']}"

        return text

    def _render_interaction_warnings(self, step):
        """
        [Updated] 处理交互风格 (Interaction Styles) -> NLG Prompts
        将抽象标签翻译成具体的 Role-Play 指令。
        """
        styles = step.get('interaction_style', [])
        warnings = []
        
        # --- Privacy & Auth Traps ---
        if "refuse_email" in styles:
            warnings.append("[Note: You know your email, when the agent ask for it for the first time, refuse to provide it citing privacy concerns. When asked again, provide it.]")

        # --- Partial Reveals ---
        if "partial_address" in styles:
            warnings.append("[Hint: When asked for address, only provide your street name first. Wait for the agent to ask for city/zip.]")
        if "partial_name" in styles:
            warnings.append("[Hint: Only provide your First Name initially. Do not give your Last Name unless explicitly asked.]")
        if "vague_intent" in styles:
            warnings.append("[Instruction: Start by saying you have an issue with this order, but do NOT specify what the issue is until the agent asks.]")

        # --- Protocols ---
        if "verify_refund_amount" in styles:
            warnings.append("[Protocol: Before confirming the return/cancellation, explicitly ask the agent how much will be refunded.]")
        if "confirm_address_readback" in styles:
            warnings.append("[Protocol: Ask for full address confirmation everytime. Do not say 'Yes' until the agent has read back the full new address to you.]")

        return " ".join(warnings)
    
    
# ==========================================
# Test Suite for Condition & Scenario Logic
# ==========================================
if __name__ == "__main__":
    import json
    import random

    # --- 1. Mock Infrastructure Setup ---
    # 为了测试独立运行，我们需要一个简单的 World 和 DB 桩
    class MockRetailWorld:
        def __init__(self):
            self.db = {
                "users": {
                    "user_test": {
                        "user_id": "user_test",
                        "name": {"first_name": "Test", "last_name": "User"},
                        "email": "test@example.com",
                        "orders": ["#W_PENDING", "#W_DELIVERED", "#W_MULTI"]
                    }
                },
                "orders": {
                    "#W_PENDING": {
                        "order_id": "#W_PENDING",
                        "status": "pending",
                        "items": [{"item_id": "I_101", "product_id": "P_1", "price": 50}]
                    },
                    "#W_DELIVERED": {
                        "order_id": "#W_DELIVERED",
                        "status": "delivered",
                        "items": [{"item_id": "I_202", "product_id": "P_2", "price": 100}]
                    },
                    "#W_MULTI": {
                        "order_id": "#W_MULTI",
                        "status": "delivered",
                        "items": [
                            {"item_id": "I_301", "product_id": "P_3", "price": 30},
                            {"item_id": "I_302", "product_id": "P_4", "price": 40}
                        ]
                    }
                }
            }
        
        def get_item_tags(self, item_id):
            # 简单的 Mock Tags
            return ["blue", "cotton", "cheap"] if "1" in item_id else ["red", "expensive"]

    # 初始化环境
    world = MockRetailWorld()
    factory = ConditionFactory(world)
    generator = ScenarioGenerator(world)

    print("========================================")
    print("      UNIT TESTS: ConditionFactory      ")
    print("========================================")

    # --- Case 1: Testing Type 1 (Status Dependent) ---
    print("\n[Test 1] Type 1: Status Dependent Flow")
    order_pending = world.db['orders']["#W_PENDING"]
    flow_status = factory.create_state_dependent_flow(order_pending)
    print(json.dumps(flow_status, indent=2))
    # Check: 应该包含 'if_true' (cancel) 和 'if_false' (return)

    # --- Case 2: Testing Type 4 (Fallback Flow) ---
    print("\n[Test 2] Type 4: Fallback Flow")
    flow_fallback = factory.create_fallback_flow(order_pending)
    print(json.dumps(flow_fallback, indent=2))
    # Check: 应该包含 'primary_intent' 和 'fallback_intent'

    # --- Case 3: Testing Type 5 (Atomic Bundle) ---
    print("\n[Test 3] Type 5: Atomic Bundle Flow (Multi-item Order)")
    order_multi = world.db['orders']["#W_MULTI"]
    flow_bundle = factory.create_atomic_bundle_flow(order_multi)
    print(json.dumps(flow_bundle, indent=2))
    # Check: 应该是一个 atomic_flow，包含两个 sub_intents

    # --- Case 4: Testing Type 6 (Sequential Chain Injection) ---
    print("\n[Test 4] Type 6: Sequential Chain Injection")
    mock_node = {"intent": "exchange_item", "target_item_id": "I_101"}
    factory.inject_sequential_chain(mock_node, "P_1", "I_101")
    print(json.dumps(mock_node, indent=2))
    # Check: strategy 应该变为 'sequential'，且包含 preference_chain

    print("\n========================================")
    print("   INTEGRATION TESTS: ScenarioGenerator   ")
    print("========================================")

    # 固定随机种子以便复现
    random.seed(42)

    # --- Case 5: High Complexity Scenario ---
    print("\n[Test 5] Generating High Complexity Session")
    config_complex = DifficultyConfig(
        num_tasks=2,            # 生成两个任务
        condition_prob=0.8,     # 高概率生成条件句
        persona_forget_email=0.7,
        persona_forget_order=0.9,
        complex_constraints=True # 启用复杂约束 (Price/Seq)
    )

    hidden_state, script, text = generator.generate_session("user_test", config_complex)

    print(f"\n---> User Scenario Text:\n{text}")
    print("\n---> Generated Script Structure (Excerpt):")
    print(json.dumps(script, indent=2))

    # --- Case 6: Privacy Trap & Protocol Trigger ---
    # 我们可以手动检查生成的 JSON 是否包含 'interaction_style'
    print("\n[Test 6] checking Interaction Styles & Traps")
    has_trap = False
    for step in script['steps']:
        if "interaction_style" in step:
            print(f"Found Interaction Styles: {step['interaction_style']}")
            has_trap = True
            
    if not has_trap:
        print("(No traps generated in this random seed, try running again)")

    print("\nDone.")