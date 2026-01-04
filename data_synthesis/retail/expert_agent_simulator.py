import copy
from typing import List, Dict, Any, Optional

class AmbiguousIntentError(Exception):
    pass

class ExpertAgentSimulator:
    """
    全知执行器 (The Oracle) - V3.0 (Fixed)
    修复：
    1. 补全所有 Missing Handlers (Address, Payment, GetDetails).
    2. 实现 Atomic Action Batching (合并多次修改/换货为单次工具调用).
    3. 修复 Constraint 解析逻辑，适配 Generator V2.
    """
    def __init__(self, world_context):
        self.world = world_context
        self.db = world_context.db

    def solve(self, session, script) -> List[Dict[str, Any]]:
        actions = []
        
        # 1. Auth (只做一次)
        actions.extend(self._resolve_auth_strategy(session))
        
        # 2. 遍历任务
        for step in script['steps']:
            target_oid = step.get('target_order_id')
            
            # Phase 2: Target Resolution (Privacy Trap & Info Gathering)
            _, location_actions = self._resolve_target_order(session, step)
            actions.extend(location_actions)
            
            # Phase 3: Business Logic
            if target_oid:
                business_actions = self._execute_step_logic(session, step, target_oid)
                actions.extend(business_actions)
            
        return actions

    def _resolve_auth_strategy(self, session) -> List[Dict]:
        """
        根据 Session 级 Auth 状态决定路径
        """
        user = self.db['users'][session.user_id]
        auth_status = session.hidden_state.get('auth_status', 'STANDARD')
        
        # STANDARD意味着直接提供，WITHHOLD意味着需要再次询问后才会提供email，但都是知道email可以用于鉴权
        if auth_status == 'STANDARD' or auth_status == 'WITHHOLD':
            return [{
                "name": "find_user_id_by_email",
                "arguments": {"email": user['email']}
            }]
        else:
            # FORGOT 会导致 Agent 必须使用 Name+Zip
            return [{
                "name": "find_user_id_by_name_zip",
                "arguments": {
                    "first_name": user['name']['first_name'],
                    "last_name": user['name']['last_name'],
                    "zip": user['address']['zip']
                }
            }]
            
    def _resolve_payment_id_with_balance_check(self, session, order, intent, price_diff):
        """
        Helper: 根据价差和余额决定最终 Payment ID
        price_diff > 0 意味着用户需要补钱
        """
        preferred_pid = intent.get('payment_method_id')
        fallback_info = intent.get('payment_fallback')
        
        if not preferred_pid or preferred_pid == "original":
            return self._get_original_payment_id(order)

        # 检查是否是 gift card 且需要补钱
        pm_info = self.world.get_payment_method_info(session.user_id, preferred_pid)
        if not pm_info: return preferred_pid # 异常情况，原样返回

        if pm_info['source'] == 'gift_card' and price_diff > 0:
            balance = pm_info.get('balance', 0.0)
            if balance < price_diff:
                # 余额不足！
                if fallback_info and fallback_info['condition'] == 'insufficient_balance':
                    # 触发 Fallback
                    return fallback_info['backup_payment_method_id']
                else:
                    # 没有 Fallback，但余额不足，这会导致 Simulator 判定任务不可行
                    # 我们返回 None 表示无法继续
                    return None
        
        return preferred_pid

    def _resolve_target_order(self, session, step_node):
        actions = []
        target_oid = step_node.get('target_order_id')
        if not target_oid: return None, []
        
        # [Fix] 查表判断该特定订单是否被记住
        known_map = session.hidden_state.get('known_order_ids', {})
        is_known = known_map.get(target_oid, False)
        
        # 即使记得 ID，Script 中如果显式包含 refuse_order_id (隐私陷阱)，也被迫查找
        force_lookup = "refuse_order_id" in step_node.get('interaction_style', [])
        
        if (not is_known) or force_lookup:
            actions.append({
                "name": "get_user_details",
                "arguments": {"user_id": session.user_id}
            })
        
        # Policy: 必须获取订单详情
        actions.append({
            "name": "get_order_details",
            "arguments": {"order_id": target_oid}
        })
        
        return target_oid, actions

    # ============================================================
    # Phase 3: Flow Router & Batching Logic (Core Fixes)
    # ============================================================
    def _execute_step_logic(self, session, step, target_oid) -> List[Dict]:
        step_type = step.get('type', 'direct')
        real_order = self.db['orders'][target_oid]
        
        # Router
        if step_type == 'direct':
            return self._execute_intent(session, real_order, step)
            
        elif step_type == 'conditional_flow':
            # 简单的状态检查逻辑
            is_pending = (real_order['status'] == 'pending')
            selected_branch = step['if_true'] if is_pending else step['if_false']
            return self._execute_intent(session, real_order, selected_branch)
            
        elif step_type == 'fallback_flow':
            # 预演 Primary，如果可行则执行，否则执行 Fallback
            if self._check_intent_feasibility(session, real_order, step['primary_intent']):
                return self._execute_intent(session, real_order, step['primary_intent'])
            else:
                return self._execute_intent(session, real_order, step['fallback_intent'])
            
        elif step_type == 'bulk_flow':
            # 类似于 Atomic Flow，但是是批量生成的 Sub Intents
            # Bulk Flow 的特点是：尝试对所有 Item 操作，如果某个不行可能就忽略或报错？
            # 假设 Requirement 是 "Intent: upgrade ALL items"，通常意味着 Atomic
            step['sub_intents'] = step.get('sub_intents', [])
            return self._execute_bulk_flow(session, real_order, step)
                
        elif step_type == 'atomic_flow':
            return self._execute_atomic_flow(session, real_order, step)
        
        elif step_type == 'independent_flow':
            return self._execute_independent_multi_flow(session, real_order, step)
        
        elif step_type == 'regret_flow':
            return self._execute_regret_logic(session, real_order, step)
                
        return []
    
    # ============================================================
    # 实现 bulk_flow 逻辑
    # ============================================================
    def _execute_bulk_flow(self, session, order, step) -> List[Dict]:
        """
        处理全单升级/降级逻辑
        """
        direction = step.get('direction', 'upgrade')
        target_oid = order['order_id']
        
        valid_plans = [] # 存储 (sub_intent, best_variant, price_diff)
        total_price_diff = 0.0
        involved_product_ids = set()

        # 1. 遍历子意图，筛选真正需要变动的项目
        for sub in step['sub_intents']:
            target_item_id = sub['target_item_id']
            # 找到当前订单里的原始物品对象
            current_item_obj = next((i for i in order['items'] if i['item_id'] == target_item_id), None)
            if not current_item_obj:
                continue

            # 探测库存，找到最贵/最便宜的 Variant
            try:
                best_variant = self._probe_inventory(session, order, sub)
            except AmbiguousIntentError:
                # 在 bulk 模式下，如果有歧义通常是因为有多个同价的最值，需要报错
                raise

            if not best_variant:
                continue

            # --- 核心价格改善逻辑 ---
            old_price = current_item_obj['price']
            new_price = best_variant['price']
            diff = new_price - old_price

            should_act = False
            if direction == 'upgrade' and new_price > old_price:
                should_act = True
            elif direction == 'downgrade' and new_price < old_price:
                should_act = True

            if should_act:
                valid_plans.append({
                    "item_id": target_item_id,
                    "new_item_id": best_variant['item_id'],
                    "product_id": current_item_obj['product_id']
                })
                total_price_diff += diff
                involved_product_ids.add(current_item_obj['product_id'])

        # 2. 检查是否有任何实际变动，如果所有物品都无法升级/降级，按需求不进行任何操作
        if not valid_plans:
            return []

        # 3. 统一支付校验
        # 即使是批量操作，我们也需要一个支付方式来处理差价
        final_payment_id = self._resolve_payment_id_with_balance_check(
            session, order, step['sub_intents'][0], total_price_diff
        )
        
        if final_payment_id is None:
            # 如果补差价时余额不足且无 fallback，转人工
            return [{"name": "transfer_to_human_agents", "arguments": {"summary": f"Cannot afford to {direction} items in order {target_oid}."}}]

        # 4. 构造 Actions 序列
        actions = []
        
        # A. 首先对涉及到的产品进行详情查询 (Policy 要求)
        for pid in involved_product_ids:
            actions.append({"name": "get_product_details", "arguments": {"product_id": pid}})

        # B. 构造合并后的工具调用
        tool_name = "modify_pending_order_items" if order['status'] == 'pending' else "exchange_delivered_order_items"
        
        actions.append({
            "name": tool_name,
            "arguments": {
                "order_id": target_oid,
                "item_ids": [p['item_id'] for p in valid_plans],
                "new_item_ids": [p['new_item_id'] for p in valid_plans],
                "payment_method_id": final_payment_id
            }
        })

        return actions

    # =========================================================================
    # 执行后悔流
    # =========================================================================
    def _execute_regret_logic(self, session, order, step) -> Dict:        
        if step['subtype'] == 'conf_regret':
            # 模式 A: 模拟器跳过 initial_intent 的写操作，只保留 final_intent 的全套动作
            # 但可能需要保留 initial_intent 产生的查询动作（如果有的话）
            return self._execute_intent(session, order, step['final_intent'])
            
        elif step['subtype'] == 'post_regret':
            # 模式 B: 两个连续的 modify_user_address
            user_id = session.user_id
            first_act = {
                "name": "modify_user_address",
                "arguments": {
                    "user_id": user_id,
                    **step['intermediate_address']
                }
            }
            second_act = {
                "name": "modify_user_address",
                "arguments": {
                    "user_id": user_id,
                    **step['original_address']
                }
            }
            
            return [first_act, second_act]
        
        else:
            raise RuntimeError(f"Unknown regret subtype: {step['subtype']}")
            

    # =========================================================================
    # 执行独立多意图流
    # =========================================================================
    def _execute_independent_multi_flow(self, session, order, step) -> List[Dict]:
        """
        各子意图独立执行，失败的子意图则忽略/不执行，不影响其他子意图，尽可能多的执行即可。
        """
        all_actions = []
        for sub in step['sub_intents']:
            try:
                # 检查可行性（库存、状态等）
                if self._check_intent_feasibility(session, order, sub):
                    # 获取该子任务的 actions
                    sub_acts = self._execute_intent(session, order, sub)
                    all_actions.extend(sub_acts)
                else:
                    pass
            except (AmbiguousIntentError, RuntimeError) as e:
                # 记录错误但不中断其他任务执行
                all_actions.append({"name": "transfer_to_human_agents", "arguments": {"summary": str(e)}})
                
        batch_tools = self._batch_tool_calls(all_actions)
        batch_tools_types = {act['name'] for act in batch_tools}
        if "exchange_delivered_order_items" in batch_tools_types and "return_delivered_order_items" in batch_tools_types:
            # 注意：如果同时有 Return 和 Exchange，需要报错
            raise AmbiguousIntentError("Cannot process both return and exchange in independent multi-flow.")
            
        return batch_tools

    def _execute_atomic_flow(self, session, order, step) -> List[Dict]:
        """
        [Fix] 处理原子操作流。
        关键点：必须将同类型的操作（如多个 modify_item）合并为一个 Tool Call。
        """
        status = order['status']
        sub_results = [] # 存储每个子意图的探测结果
        all_feasible = True

        # --- 1. 探测阶段 (Probing Phase) ---
        all_sub_intents = {sub['intent'] for sub in step['sub_intents']}
        if "return_item" in all_sub_intents and "exchange_item" in all_sub_intents:
            all_feasible = False
        
        for sub in step['sub_intents']:
            res = {"intent": sub, "feasible": False, "variant": None, "diff": 0.0}
            try:
                # 检查 Policy
                if status == 'pending' and 'return' in sub['intent']:
                    res["feasible"] = False
                elif status == 'delivered' and 'modify' in sub['intent']:
                    res["feasible"] = False
                elif sub['intent'] in ['exchange_item', 'modify_item']:
                    # 尝试寻找库存
                    variant = self._probe_inventory(session, order, sub)
                    if variant:
                        res["variant"] = variant
                        res["feasible"] = True
                        old_item = next(i for i in order['items'] if i['item_id'] == sub['target_item_id'])
                        res["diff"] = variant['price'] - old_item['price']
                elif sub['intent'] == 'return_item':
                    res["feasible"] = (status == 'delivered')
                
                if not res["feasible"]:
                    all_feasible = False
            except AmbiguousIntentError:
                raise 
            except Exception:
                all_feasible = False
            
            sub_results.append(res)

        # --- 2. 决策阶段 (Decision Phase) ---
        # 情况 A: 全部可行 -> 执行原子合并
        if all_feasible:
            total_price_diff = sum(r['diff'] for r in sub_results)
            final_payment_id = self._resolve_payment_id_with_balance_check(
                session, order, step['sub_intents'][0], total_price_diff
            )
            
            if final_payment_id is None:
                # 即使库存够，但总钱不够，也属于业务不可行 (转人工)
                return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Total cost exceeds balance."}}]
            
            # 构造并合并 Actions
            raw_actions = []
            for r in sub_results:
                act = self._execute_intent_with_context(session, order, r['intent'], r['variant'], final_payment_id)
                raw_actions.extend(act)
            return self._batch_tool_calls(raw_actions)

        # 情况 B: 存在不可行项 -> 应用 Failure Strategy
        strategy = step.get('failure_strategy', 'none')

        if strategy == 'none':
            # 用户说：如果不能同时完成，就什么都别做。返回空列表，Agent 的正确行为是不调用任何修改工具，只告知用户无法完成。
            return []

        # 筛选出可行的备选项
        feasible_options = [r for r in sub_results if r['feasible']]
        
        if not feasible_options:
            # 连一个可行的都没有，只能转人工（策略性失败）
            return [{"name": "transfer_to_human_agents", "arguments": {"summary": "No items in the bundle are feasible."}}]

        # 根据偏好挑选唯一的一个动作
        selected = None
        if strategy == 'prefer_cheapest':
            selected = min(feasible_options, key=lambda x: x['diff'])
        elif strategy == 'prefer_most_expensive':
            selected = max(feasible_options, key=lambda x: x['diff'])
        elif strategy == 'prefer_exchange':
            exchange_candidates = [r for r in feasible_options if r['intent']['intent'] == 'exchange_item']
            if len(exchange_candidates) == 1:
                selected = exchange_candidates[0]
            else:
                raise AmbiguousIntentError(f"Expected exactly one feasible exchange_item, found {len(exchange_candidates)}")
        elif strategy == 'prefer_return':
            return_candidates = [r for r in feasible_options if r['intent']['intent'] == 'return_item']
            if len(return_candidates) == 1:
                selected = return_candidates[0]
            else:
                raise AmbiguousIntentError(f"Expected exactly one feasible return_item, found {len(return_candidates)}")
        else:
            raise RuntimeError(f"Unknown failure strategy: {strategy}")

        final_payment_id = self._resolve_payment_id_with_balance_check(
            session, order, selected['intent'], selected['diff']
        )
        if final_payment_id is None:
            return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Balance insufficient for the backup option."}}]

        return self._execute_intent_with_context(
            session, order, selected['intent'], selected['variant'], final_payment_id
        )

    def _batch_tool_calls(self, actions: List[Dict]) -> List[Dict]:
        """合并规则：Modify 和 Exchange 的 API 支持 List 参数，必须合并。"""
        batched = []
        # 临时存储需要合并的操作
        # Key: tool_name, Value: arguments
        pending_batches = {
            "modify_pending_order_items": {"item_ids": [], "new_item_ids": [], "payment_method_id": None, "order_id": None},
            "exchange_delivered_order_items": {"item_ids": [], "new_item_ids": [], "payment_method_id": None, "order_id": None},
            "return_delivered_order_items": {"item_ids": [], "payment_method_id": None, "order_id": None}
        }
        
        for act in actions:
            name = act['name']
            args = act['arguments']
            
            if name in pending_batches:
                # 记录 Order ID (假设同一批次 order_id 相同)
                pending_batches[name]['order_id'] = args['order_id']
                pending_batches[name]['payment_method_id'] = args['payment_method_id'] # 后盖前，通常一致
                
                # 合并 Lists
                if "item_ids" in args:
                    # 注意：tool定义的参数是 list，但 _execute_intent 生成的可能是 list 也可能是单个
                    # 现有的 _execute_intent 生成的是 list (e.g. item_ids: [x])
                    pending_batches[name]['item_ids'].extend(args['item_ids'])
                
                if "new_item_ids" in args:
                    pending_batches[name]['new_item_ids'].extend(args['new_item_ids'])
            else:
                # 不需要合并的 Action (如 get_product_details)，直接放行
                batched.append(act)
                
        # 将合并后的操作转换回 Action Dict
        for name, batch_data in pending_batches.items():
            if batch_data['item_ids']:
                # 构造最终参数
                final_args = {
                    "order_id": batch_data['order_id'],
                    "item_ids": batch_data['item_ids'],
                    "payment_method_id": batch_data['payment_method_id']
                }
                if name != "return_delivered_order_items":
                    final_args["new_item_ids"] = batch_data['new_item_ids']
                
                # 按照逻辑顺序，Update 操作通常在 Get 操作之后。
                # 这里的 batched 目前只包含 Get 操作，我们将 Update 追加在最后
                batched.append({
                    "name": name,
                    "arguments": final_args
                })
                
        return batched

    # ============================================================
    # Phase 4: Intent Handlers (Updated)
    # ============================================================
    def _execute_intent(self, session, order, intent_node) -> List[Dict]:
        intent_type = intent_node['intent']
        
        # [Fix] 补全所有 Handlers
        if intent_type == 'cancel_order':
            return self._handle_cancel(order, intent_node)
        elif intent_type == 'return_item':
            return self._handle_return(order, intent_node)
        elif intent_type == 'exchange_item':
            return self._handle_exchange(session, order, intent_node)
        elif intent_type == 'modify_item':
            return self._handle_modify_item(session, order, intent_node)
        elif intent_type == 'modify_pending_order_address':
            return self._handle_modify_address(session, order, intent_node)
        elif intent_type == 'modify_pending_order_payment':
            return self._handle_modify_payment(session, order, intent_node)
        elif intent_type == 'get_order_details':
            target = intent_node.get('query_target', 'status')
            oid = order['order_id']
            action = {"name": "get_order_details", "arguments": {"order_id": oid}}
            communication = []
            if target == 'status':
                communication.append(order['status'])
            elif target == 'tracking_id':
                # 提取第一个 tracking ID
                tid = order.get('fulfillments', [{}])[0].get('tracking_id', ['N/A'])[0]
                communication.append(tid)
            elif 'item_attribute' in target:
                attr = target.split(':')[-1]
                item = next(i for i in order['items'] if i['item_id'] == intent_node['target_item_id'])
                val = item.get('options', {}).get(attr, 'unknown')
                communication.append(val)
            action['communication'] = communication
            return [action] 
            
        return []

    def _execute_intent_with_context(self, session, order, intent_node, variant, payment_id) -> List[Dict]:
        """
        [New Helper] 类似于之前的 _execute_intent，但使用已确定的上下文
        """
        intent_type = intent_node['intent']
        oid = order['order_id']
        iid = intent_node.get('target_item_id')

        if intent_type in ['cancel_order', 'modify_pending_order_address', 'modify_pending_order_payment', 'get_order_details']:
            return self._execute_intent(session, order, intent_node) # 备注：逻辑保持不变
        
        elif intent_type == 'return_item':
            return [{
                "name": "return_delivered_order_items",
                "arguments": {"order_id": oid, "item_ids": [iid], "payment_method_id": payment_id}
            }]
            
        elif intent_type in ['exchange_item', 'modify_item']:
            tool_name = "exchange_delivered_order_items" if intent_type == 'exchange_item' else "modify_pending_order_items"
            product_name = self.world.get_item_name_by_item_id(variant['item_id'])
            product_id = self.world.get_product_id_by_name(product_name)
            return [
                {"name": "get_product_details", "arguments": {"product_id": product_id}},
                {
                    "name": tool_name,
                    "arguments": {
                        "order_id": oid,
                        "item_ids": [iid],
                        "new_item_ids": [variant['item_id']],
                        "payment_method_id": payment_id
                    }
                }
            ]

        else:
            raise ValueError(f"Unsupported intent type in context execution: {intent_type}")


    # --- New & Updated Handlers ---

    def _handle_modify_address(self, session, order, intent) -> List[Dict]:
        """
        [Fixed] 移除硬编码地址 (123 New St)。
        必须从 Intent 读取 new_address。
        """
        if order['status'] != 'pending':
            return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Order not pending."}}]
        
        # 从 Intent 读取
        new_addr = intent.get('new_address')
        
        if not new_addr:
            # 如果 Generator 没提供地址，模拟器不应该编造
            return [{"name": "transfer_to_human_agents", "arguments": {"summary": "New address details missing."}}]
        
        return [{
            "name": "modify_pending_order_address",
            "arguments": {
                "order_id": order['order_id'],
                **new_addr # 展开字典: address1, city, zip, etc.
            }
        }]

    def _handle_modify_payment(self, session, order, intent) -> List[Dict]:
        """
        [Fixed] 移除随机选择逻辑。
        现在完全依赖 intent 提供 target_payment_method_id。
        """
        if order['status'] != 'pending':
            return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Order not pending."}}]
        
        # 1. 从 Intent 读取 Generator 指定的目标支付方式
        target_payment = intent.get('target_payment_method_id')
        
        # 2. 校验：如果生成器没生成，这是一个 Bug，或者我们需要确定性的 Fallback (不建议)
        if not target_payment:
            # 严格模式：如果没有指定改换成什么，则无法执行修改
            # 这种情况通常是 Generator 的责任，但Simulator需要防御性编程
            return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Target payment method not specified."}}]

        return [{
            "name": "modify_pending_order_payment",
            "arguments": {
                "order_id": order['order_id'],
                "payment_method_id": target_payment
            }
        }]

    def _handle_exchange(self, session, order, intent) -> List[Dict]:
        """
        [Fixed] 支付方式逻辑优化：Intent指定 > 原始支付方式
        """
        actions = []
        target_item_id = intent['target_item_id']
        target_item_obj = next((i for i in order['items'] if i['item_id'] == target_item_id), None)
        if not target_item_obj: return []
        
        # 1. Get Details
        actions.append({"name": "get_product_details", "arguments": {"product_id": target_item_obj['product_id']}})
        
        # 2. Probe Inventory
        best_variant = self._probe_inventory(session, order, intent)
        
        if best_variant:
            target_item_obj = next(i for i in order['items'] if i['item_id'] == intent['target_item_id'])
            price_diff = best_variant['price'] - target_item_obj['price']
        else:
            price_diff = 0.0
        
        # 确定支付方式 (用于补差价或退差价)
        payment_id = self._resolve_payment_id_with_balance_check(session, order, intent, price_diff)

        if best_variant:
            actions.append({
                "name": "exchange_delivered_order_items",
                "arguments": {
                    "order_id": order['order_id'],
                    "item_ids": [target_item_id],
                    "new_item_ids": [best_variant['item_id']],
                    "payment_method_id": payment_id
                }
            })
        else:
            # Fallback Logic (Refund)
            if intent.get('strategy') == 'sequential':
                if intent['preference_chain'][-1]['action'] == 'refund':
                    actions.append({
                        "name": "return_delivered_order_items",
                        "arguments": {
                            "order_id": order['order_id'],
                            "item_ids": [target_item_id],
                            "payment_method_id": payment_id
                        }
                    })
                    return actions
            
            actions.append({"name": "transfer_to_human_agents", "arguments": {"summary": "Exchange target unavailable."}})
            
        return actions

    def _handle_modify_item(self, session, order, intent) -> List[Dict]:
        """
        [Fixed] 支付方式逻辑优化：Intent指定 > 原始支付方式
        """
        actions = []
        target_item_id = intent['target_item_id']
        target_item_obj = next((i for i in order['items'] if i['item_id'] == target_item_id), None)
        
        actions.append({"name": "get_product_details", "arguments": {"product_id": target_item_obj['product_id']}})
        
        best_variant = self._probe_inventory(session, order, intent)
        
        if best_variant:
            target_item_obj = next(i for i in order['items'] if i['item_id'] == intent['target_item_id'])
            price_diff = best_variant['price'] - target_item_obj['price']
        else:
            price_diff = 0.0
        
        # 确定支付方式 (用于补差价或退差价)
        payment_id = self._resolve_payment_id_with_balance_check(session, order, intent, price_diff)

        if best_variant:
            actions.append({
                "name": "modify_pending_order_items",
                "arguments": {
                    "order_id": order['order_id'],
                    "item_ids": [target_item_id],
                    "new_item_ids": [best_variant['item_id']],
                    "payment_method_id": payment_id
                }
            })
        else:
            actions.append({"name": "transfer_to_human_agents", "arguments": {"summary": "Modification target unavailable."}})
        return actions

    def _handle_cancel(self, order, intent) -> List[Dict]:
        if order['status'] != 'pending':
             return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Order not pending."}}]
        return [{
            "name": "cancel_pending_order",
            "arguments": {
                "order_id": order['order_id'],
                "reason": intent.get('reason', 'changed mind')
            }
        }]

    def _handle_return(self, order, intent) -> List[Dict]:
        """
        [Fixed] 支付方式逻辑优化：Intent指定 > 原始支付方式
        """
        if order['status'] != 'delivered':
             return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Order not delivered."}}]
        
        # 优先使用 Intent 指定的 (例如用户明确要求退到 Gift Card), 否则回退到原始支付方式
        payment_id = intent.get('payment_method_id', None)
        if not payment_id or payment_id == "original":
            payment_id = self._get_original_payment_id(order)

        return [{
            "name": "return_delivered_order_items",
            "arguments": {
                "order_id": order['order_id'],
                "item_ids": [intent['target_item_id']],
                "payment_method_id": payment_id
            }
        }]

    # ============================================================
    # Inventory Probing & Constraint Logic (Fixed)
    # ============================================================
    def _check_intent_feasibility(self, session, order, intent_node) -> bool:
        """检查意图是否可行（状态检查 + 库存检查）"""
        intent_type = intent_node['intent']
        status = order['status']
        
        if intent_type == 'cancel_order': return status == 'pending'
        if intent_type == 'modify_pending_order_address': return status == 'pending'
        if intent_type == 'modify_pending_order_payment': return status == 'pending'
        
        if intent_type == 'modify_item':
            if status != 'pending': return False
            try:
                return self._probe_inventory(session, order, intent_node) is not None
            except AmbiguousIntentError:
                raise 
                
        if intent_type in ['return_item', 'exchange_item']:
            if status != 'delivered': return False
            if intent_type == 'exchange_item':
                 return self._probe_inventory(session, order, intent_node) is not None
        
        return True

    def _probe_inventory(self, session, order, intent_node) -> Optional[Dict]:
        """根据意图中的偏好和约束，寻找合适的唯一的库存物品"""
        
        target_item_id = intent_node.get('target_item_id')
        target_item_obj = next((i for i in order['items'] if i['item_id'] == target_item_id), None)
        if not target_item_obj: return None
        
        product_id = target_item_obj['product_id']
        constraints = intent_node.get('constraints', [])

        def solve_single_criteria(tags_list, price_condition=None):
            # [Fix] 传入 tags_list 而不是 dict
            candidates = self.world.find_items_by_criteria(product_id, tags_list)
                
            valid_candidates = []
            for item in candidates:
                if not item['available']: continue
                if item['item_id'] == target_item_id: continue # 不能换成自己
                
                if self._check_constraints(item, target_item_obj, constraints):
                    valid_candidates.append(item)
                    
            # 价格条件处理
            if price_condition == 'cheapest' and valid_candidates:
                min_price = min(vc['price'] for vc in valid_candidates)
                valid_candidates = [vc for vc in valid_candidates if vc['price'] == min_price]
            elif price_condition == 'most_expensive' and valid_candidates:
                max_price = max(vc['price'] for vc in valid_candidates)
                valid_candidates = [vc for vc in valid_candidates if vc['price'] == max_price]
            
            if len(valid_candidates) == 0: return None
            if len(valid_candidates) == 1: return valid_candidates[0]
            raise AmbiguousIntentError(f"Ambiguous intent for product {product_id}.")

        # Sequential Strategy
        if intent_node.get('strategy') == 'sequential':
            for pref in intent_node['preference_chain']:
                if pref['action'] == 'refund': continue
                result = solve_single_criteria(pref['tags'])
                if result: return result
            return None
            
        # Standard Strategy
        else:
            search_tags, price_condition = self._extract_search_tags(constraints)
            
            return solve_single_criteria(search_tags, price_condition)

    def _extract_search_tags(self, constraints: List[Dict]) -> List[str]:
        """[New] 从复杂约束中提取出用于 RetailWorld 检索的 Tags"""
        price_condition = None # cheapest / most_expensive
        tags = []
        for c in constraints:
            if c['type'] == 'attribute_match' and c['operator'] == 'has_all':
                tags.extend(c['tags'])
            if c['type'] == 'price_condition':
                price_condition = c['condition']
        return tags, price_condition

    def _check_constraints(self, new_variant: Dict, old_item: Dict, constraints: List[Dict]) -> bool:
        """检查数值约束和排除约束"""
        new_item_tags = self.world.get_item_tags(new_variant['item_id'])

        for c in constraints:
            c_type = c.get('type')
            op = c.get('operator')

            if c_type == 'price_check':
                p_new = new_variant['price']
                p_old = old_item['price']
                if op == 'lt' and not (p_new < p_old): return False
                if op == 'lte' and not (p_new <= p_old): return False
                if op == 'gt' and not (p_new > p_old): return False
                if op == 'gte' and not (p_new >= p_old): return False
                
            elif c_type == 'attribute_match':
                target_tags = set(c.get('tags', []))
                if op == 'has_all' and not target_tags.issubset(new_item_tags):
                    return False
                if op == 'not_in' and not target_tags.isdisjoint(new_item_tags):
                    return False
        return True

    def _get_payment_method(self, user_id):
        # 简单 Helper，实际可以做的更复杂
        if user_id:
            user = self.db['users'].get(user_id)
            if user and user.get('payment_methods'):
                return list(user['payment_methods'].values())[0]['id']
        return "gift_card_0000000"
    
    def _get_original_payment_id(self, order: Dict) -> str:
        """从订单历史中提取原始支付方式 ID"""
        history = order.get('payment_history', [])
        if history:
            # 假设第一条记录是初始支付
            return history[0].get('payment_method_id', 'unknown_payment_id')
        # 如果历史为空（数据异常），回退到None，由Tool自行处理或报错
        return None