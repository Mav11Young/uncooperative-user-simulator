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
        # [Fix] 0. 在执行前检查 script 是否包含多个 modify_pending_order_address 意图
        modify_address_count = self._count_modify_address_intents(script)
        if modify_address_count > 1:
            raise RuntimeError(f"Invalid script: Found {modify_address_count} modify_pending_order_address intents. Only one modify address operation is allowed per session.")
        
        actions = []
        
        # 1. Auth (只做一次)
        actions.extend(self._resolve_auth_strategy(session))
        
        # 2. 遍历任务
        for step in script['steps']:
            step_type = step.get('type', 'direct')
            target_oid = step.get('target_order_id')
            
            # 新功能: 比较查询和聚合查询不需要target_order_id
            if step_type in ['compare_query', 'aggregate_query']:
                business_actions = self._execute_step_logic(session, step, None)
                actions.extend(business_actions)
                continue
            
            # Phase 2: Target Resolution (Privacy Trap & Info Gathering)
            _, location_actions = self._resolve_target_order(session, step)
            actions.extend(location_actions)
            
            # Phase 3: Business Logic
            if target_oid:
                business_actions = self._execute_step_logic(session, step, target_oid)
                actions.extend(business_actions)
            
        return actions

    def _count_modify_address_intents(self, script) -> int:
        """
        递归统计 script 中 modify_pending_order_address 意图的数量
        """
        count = 0
        
        def count_in_node(node):
            nonlocal count
            if isinstance(node, dict):
                intent = node.get('intent')
                if intent == 'modify_pending_order_address':
                    count += 1
                # 检查 conditional_flow 的分支
                if node.get('type') == 'conditional_flow':
                    count_in_node(node.get('if_true', {}))
                    count_in_node(node.get('if_false', {}))
                # 检查 fallback_flow 的分支
                if node.get('type') == 'fallback_flow':
                    count_in_node(node.get('primary_intent', {}))
                    count_in_node(node.get('fallback_intent', {}))
                # 检查 regret_flow
                if node.get('type') == 'regret_flow' and node.get('subtype') == 'post_regret':
                    if node.get('intent') == 'modify_user_address':
                        count += 1
                # 递归检查所有值
                for v in node.values():
                    count_in_node(v)
            elif isinstance(node, list):
                for item in node:
                    count_in_node(item)
        
        # 遍历 script 的所有 steps
        for step in script.get('steps', []):
            count_in_node(step)
        
        return count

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
            
    def _resolve_unified_payment_method(self, order, sub_intents: List[Dict]) -> Optional[str]:
        """
        统一多个子意图的付款方式。
        
        规则：
        1. 默认是 original
        2. 如果只有一个指定了，优先使用指定的那个
        3. 如果多个都指定了且不一样，raise 错误
        4. 如果都没有指定，默认使用 original
        
        Returns:
            统一的 payment_method_id（可能是 "original" 或具体的 payment_id）
        """
        # 收集所有指定的 payment_method_id（排除 None、"original" 和空字符串）
        specified_payment_ids = []
        for sub_intent in sub_intents:
            payment_id = sub_intent.get('payment_method_id')
            if payment_id and payment_id != "original" and payment_id != "":
                specified_payment_ids.append(payment_id)
        
        # 如果没有指定任何付款方式，返回 None 表示使用 original
        if not specified_payment_ids:
            return None
        
        # 去重
        unique_payment_ids = list(set(specified_payment_ids))
        
        # 如果只有一个唯一的指定付款方式，使用它
        if len(unique_payment_ids) == 1:
            return unique_payment_ids[0]
        
        # 如果多个都指定了且不一样，raise 错误
        raise RuntimeError(
            f"Inconsistent payment methods in flow: found {unique_payment_ids}. "
            f"All sub-intents must use the same payment method."
        )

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
        real_order = self.db['orders'].get(target_oid) if target_oid else None
        
        # 新功能: 处理比较查询和聚合查询
        if step_type == 'compare_query':
            return self._execute_compare_query(session, step)
        elif step_type == 'aggregate_query':
            return self._execute_aggregate_query(session, step)
        
        # Router
        if step_type == 'direct':
            return self._execute_intent(session, real_order, step)
            
        elif step_type == 'conditional_flow':
            # 支持多种条件类型的检查逻辑
            condition_type = step.get('condition_type', 'status_check')
            condition_result = False
            communication_value = None
            
            actions = []
            
            # 根据不同条件类型检查条件
            if condition_type == 'status_check':
                # 从 step 中获取要检查的状态（默认为 'pending' 以保持向后兼容）
                check_status = step.get('condition_status', 'pending')
                condition_result = (real_order['status'] == check_status)
                communication_value = real_order['status']
            elif condition_type == 'total_amount_check':
                total_amount = sum(item['price'] for item in real_order['items'])
                threshold = step.get('condition_threshold', 100.0)
                operator = step.get('condition_operator', '>=')
                if operator == '>=':
                    condition_result = total_amount >= threshold
                else:  # operator == '<'
                    condition_result = total_amount < threshold
                communication_value = f"${total_amount}"
            elif condition_type == 'item_count_check':
                item_count = len(real_order['items'])
                condition_direction = step.get('condition_direction', True)
                if condition_direction:
                    condition_result = (item_count == 1)
                else:
                    condition_result = (item_count != 1)
                communication_value = str(item_count)
            elif condition_type == 'has_tracking_check':
                has_tracking = len(real_order.get('fulfillments', [])) > 0 and \
                              any(f.get('tracking_id') for f in real_order.get('fulfillments', []))
                condition_direction = step.get('condition_direction', True)
                if condition_direction:
                    condition_result = has_tracking
                else:
                    condition_result = not has_tracking
                # 如果有 tracking number，提取第一个 tracking ID 并加入 communication
                # 如果没有 tracking number，则不添加 communication_value
                if has_tracking:
                    tracking_id = None
                    for f in real_order.get('fulfillments', []):
                        if f.get('tracking_id'):
                            tracking_id = f['tracking_id']
                            if isinstance(tracking_id, list) and tracking_id:
                                tracking_id = tracking_id[0]
                            elif isinstance(tracking_id, str):
                                pass  # already a string
                            break
                    communication_value = tracking_id if tracking_id else None
                else:
                    communication_value = None  # 没有 tracking_id，不需要添加到 communication
            elif condition_type == 'payment_method_check':
                payment_history = real_order.get('payment_history', [])
                if payment_history:
                    payment_id = payment_history[0].get('payment_method_id', '')
                    user = self.db['users'].get(real_order['user_id'])
                    if user:
                        payment_method = user.get('payment_methods', {}).get(payment_id, {})
                        check_source = step.get('condition_payment_source', 'gift_card')
                        condition_result = (payment_method.get('source') == check_source)
                        # communication 中包含 payment_method_id
                        communication_value = payment_id
                    else:
                        # Fallback: 默认使用 status_check
                        condition_result = (real_order['status'] == 'pending')
                        communication_value = real_order['status']
                else:
                    condition_result = (real_order['status'] == 'pending')
                    communication_value = real_order['status']
            elif condition_type == 'item_availability_check':
                # 新功能: 库存可用性检查
                target_item_id = step.get('target_item_for_check')
                if target_item_id:
                    target_item_obj = next((i for i in real_order['items'] if i['item_id'] == target_item_id), None)
                    if target_item_obj:
                        # 使用_probe_inventory检查是否有可用的替代品
                        # 创建一个简单的intent node用于检查
                        temp_intent = {
                            "intent": "exchange_item",
                            "target_item_id": target_item_id,
                            "constraints": []
                        }
                        try:
                            variant = self._probe_inventory(session, real_order, temp_intent)
                            condition_result = (variant is not None)
                            if variant:
                                communication_value = f"alternative available for {target_item_obj.get('name', 'item')}"
                            else:
                                communication_value = None
                        except Exception:
                            condition_result = False
                            communication_value = None
                    else:
                        condition_result = False
                        communication_value = None
                else:
                    # Fallback
                    condition_result = (real_order['status'] == 'delivered')
                    communication_value = real_order['status']
            else:
                # 默认使用 status_check
                condition_result = (real_order['status'] == 'pending')
                communication_value = real_order['status']
            
            # 添加 get_order_details 以获取相关信息，并将结果加入 communication
            # 对于所有条件类型，如果 communication_value 不为 None，则添加到 communication
            detail_action = {
                "name": "get_order_details",
                "arguments": {"order_id": real_order['order_id']}
            }
            if communication_value is not None:
                detail_action["communication"] = [communication_value]
            actions.append(detail_action)
            
            selected_branch = step['if_true'] if condition_result else step['if_false']
            branch_actions = self._execute_intent(session, real_order, selected_branch)
            actions.extend(branch_actions)
            return actions
            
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
        
        注意：所有子意图必须使用统一的付款方式。
        """
        # 统一所有子意图的付款方式（在执行前检查，如果有冲突则提前报错）
        unified_payment_id = self._resolve_unified_payment_method(order, step['sub_intents'])
        
        # 创建一个子意图的副本，应用统一的 payment_method_id（避免修改原始数据）
        normalized_sub_intents = []
        for sub in step['sub_intents']:
            sub_copy = sub.copy()
            # 如果子意图没有指定 payment_method_id 或指定的是 "original"，使用统一的
            if 'payment_method_id' not in sub_copy or sub_copy.get('payment_method_id') in (None, "original", ""):
                sub_copy['payment_method_id'] = unified_payment_id
            normalized_sub_intents.append(sub_copy)
        
        all_actions = []
        for sub in normalized_sub_intents:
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
            # 统一所有子意图的付款方式
            unified_payment_id = self._resolve_unified_payment_method(order, step['sub_intents'])
            
            total_price_diff = sum(r['diff'] for r in sub_results)
            
            # 使用统一的 payment_id，但需要检查余额（如果使用 gift_card 且需要补钱）
            # 创建一个临时的 intent 对象用于余额检查
            temp_intent = {'payment_method_id': unified_payment_id}
            final_payment_id = self._resolve_payment_id_with_balance_check(
                session, order, temp_intent, total_price_diff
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

        # 对于失败策略情况，仍然统一所有子意图的付款方式
        unified_payment_id = self._resolve_unified_payment_method(order, step['sub_intents'])
        
        # 使用统一的 payment_id 进行余额检查
        temp_intent = {'payment_method_id': unified_payment_id}
        final_payment_id = self._resolve_payment_id_with_balance_check(
            session, order, temp_intent, selected['diff']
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
                fulfillments = order.get('fulfillments', [])
                if fulfillments and fulfillments[0].get('tracking_id'):
                    tid = fulfillments[0]['tracking_id']
                    if isinstance(tid, list) and tid:
                        tid = tid[0]
                    communication.append(tid)
            elif target == 'payment_method_id':
                # 查询订单使用的支付方式 ID
                payment_history = order.get('payment_history', [])
                if payment_history:
                    payment_id = payment_history[0].get('payment_method_id', '')
                    communication.append(payment_id)
            elif target == 'payment_method_balance':
                # 查询支付方式余额（如果是 gift_card）
                payment_history = order.get('payment_history', [])
                if payment_history:
                    payment_id = payment_history[0].get('payment_method_id', '')
                    user = self.db['users'].get(order['user_id'])
                    if user:
                        payment_method = user.get('payment_methods', {}).get(payment_id, {})
                        if payment_method.get('source') == 'gift_card':
                            balance = payment_method.get('balance', 0.0)
                            communication.append(f"${balance:.2f}")
            elif target == 'order_total_amount':
                # 查询订单总金额
                total_amount = sum(item['price'] for item in order['items'])
                communication.append(f"${total_amount:.2f}")
            elif target == 'item_count':
                # 查询订单中物品数量
                item_count = len(order['items'])
                communication.append(str(item_count))
            elif target.startswith('shipping_address:'):
                # 查询配送地址的特定部分（如 city, state, address1, address2, zip）
                addr_field = target.split(':')[-1]  # 提取字段名，如 'city', 'state' 等
                address = order.get('address', {})
                if address and address.get(addr_field):
                    # 只返回指定字段的值
                    communication.append(address[addr_field])
            elif 'item_attribute' in target:
                # 查询物品属性
                attr = target.split(':')[-1]
                target_item_id = intent_node.get('target_item_id')
                if target_item_id:
                    item = next((i for i in order['items'] if i['item_id'] == target_item_id), None)
                    if item:
                        val = item.get('options', {}).get(attr, 'unknown')
                        communication.append(val)
            
            if communication:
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
            
            elif c_type == 'budget_constraint':
                # 新功能: 预算约束检查
                budget_type = c.get('budget_type')
                p_new = new_variant['price']
                p_old = old_item['price']
                
                if budget_type == 'absolute_max':
                    # 检查新价格是否超过预算上限
                    max_price = c.get('max_total_price', float('inf'))
                    if p_new > max_price:
                        return False
                elif budget_type == 'price_diff_max':
                    # 检查差价是否超过上限(只检查增加的情况)
                    max_diff = c.get('max_price_diff', float('inf'))
                    price_diff = p_new - p_old
                    if price_diff > max_diff:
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
    
    def _execute_compare_query(self, session, step) -> List[Dict]:
        """
        新功能: 执行比较查询
        比较多个订单的信息，例如: "哪个订单金额最高?"
        """
        user_id = step.get('user_id', session.user_id)
        compare_type = step.get('compare_type', 'highest_amount')
        
        user = self.db['users'].get(user_id)
        if not user:
            return []
        
        actions = []
        
        # 首先获取所有订单详情
        order_ids = user.get('orders', [])
        for oid in order_ids:
            actions.append({
                "name": "get_order_details",
                "arguments": {"order_id": oid}
            })
        
        # 根据比较类型，计算结果并添加到communication
        result_order_id = None
        result_value = None
        
        if compare_type in ['highest_amount', 'lowest_amount']:
            # 计算每个订单的总金额
            order_amounts = {}
            for oid in order_ids:
                order = self.db['orders'].get(oid)
                if order:
                    total = sum(item['price'] for item in order.get('items', []))
                    order_amounts[oid] = total
            
            if order_amounts:
                if compare_type == 'highest_amount':
                    result_order_id = max(order_amounts, key=order_amounts.get)
                    result_value = f"${order_amounts[result_order_id]:.2f}"
                else:
                    result_order_id = min(order_amounts, key=order_amounts.get)
                    result_value = f"${order_amounts[result_order_id]:.2f}"
        
        elif compare_type == 'most_items':
            # 计算每个订单的物品数量
            order_item_counts = {}
            for oid in order_ids:
                order = self.db['orders'].get(oid)
                if order:
                    order_item_counts[oid] = len(order.get('items', []))
            
            if order_item_counts:
                result_order_id = max(order_item_counts, key=order_item_counts.get)
                result_value = str(order_item_counts[result_order_id])
        
        elif compare_type in ['earliest_order', 'latest_order']:
            # 根据订单创建时间比较
            order_times = {}
            for oid in order_ids:
                order = self.db['orders'].get(oid)
                if order and 'created_at' in order:
                    order_times[oid] = order['created_at']
            
            if order_times:
                if compare_type == 'earliest_order':
                    result_order_id = min(order_times, key=order_times.get)
                else:
                    result_order_id = max(order_times, key=order_times.get)
                result_value = order_times[result_order_id]
        
        # 将结果信息添加到最后一个action的communication中
        if result_order_id and actions:
            if result_value:
                actions[-1]["communication"] = [result_order_id, result_value]
            else:
                actions[-1]["communication"] = [result_order_id]
        
        return actions
    
    def _execute_aggregate_query(self, session, step) -> List[Dict]:
        """
        新功能: 执行聚合查询
        聚合查询用户历史数据，例如: "我今年总共花了多少钱?"
        """
        user_id = step.get('user_id', session.user_id)
        aggregate_type = step.get('aggregate_type', 'total_spent')
        
        user = self.db['users'].get(user_id)
        if not user:
            return []
        
        actions = []
        
        # 首先获取所有订单详情
        order_ids = user.get('orders', [])
        for oid in order_ids:
            actions.append({
                "name": "get_order_details",
                "arguments": {"order_id": oid}
            })
        
        # 根据聚合类型，计算结果并添加到communication
        result_value = None
        
        if aggregate_type == 'total_spent':
            # 计算所有订单的总金额
            total = 0.0
            for oid in order_ids:
                order = self.db['orders'].get(oid)
                if order and order.get('status') != 'canceled':
                    total += sum(item['price'] for item in order.get('items', []))
            result_value = f"${total:.2f}"
        
        elif aggregate_type == 'total_spent_delivered':
            # 计算已完成订单的总金额
            total = 0.0
            for oid in order_ids:
                order = self.db['orders'].get(oid)
                if order and order.get('status') == 'delivered':
                    total += sum(item['price'] for item in order.get('items', []))
            result_value = f"${total:.2f}"
        
        elif aggregate_type in ['count_pending', 'count_delivered', 'count_all']:
            # 计算订单数量
            count = 0
            for oid in order_ids:
                order = self.db['orders'].get(oid)
                if order:
                    if aggregate_type == 'count_pending' and order.get('status') == 'pending':
                        count += 1
                    elif aggregate_type == 'count_delivered' and order.get('status') == 'delivered':
                        count += 1
                    elif aggregate_type == 'count_all':
                        count += 1
            result_value = str(count)
        
        elif aggregate_type == 'average_order_amount':
            # 计算平均订单金额
            total = 0.0
            count = 0
            for oid in order_ids:
                order = self.db['orders'].get(oid)
                if order and order.get('status') != 'canceled':
                    total += sum(item['price'] for item in order.get('items', []))
                    count += 1
            if count > 0:
                result_value = f"${(total / count):.2f}"
            else:
                result_value = "$0.00"
        
        # 将结果信息添加到最后一个action的communication中
        if result_value and actions:
            actions[-1]["communication"] = [result_value]
        
        return actions