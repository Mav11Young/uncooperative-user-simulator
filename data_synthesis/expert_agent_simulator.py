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

    # ... (Auth 和 Target Resolution 代码保持不变，略去以节省篇幅) ...
    # 假设 _resolve_auth_strategy 和 _resolve_target_order 与上一版相同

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

    def _resolve_target_order(self, session, step_node):
        actions = []
        target_oid = step_node.get('target_order_id')
        if not target_oid: return None, []
        
        # [Fix] 查表判断该特定订单是否被记住
        known_map = session.hidden_state.get('known_order_ids', {})
        is_known = known_map.get(target_oid, False) # 默认 True 以防万一
        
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
                
        elif step_type == 'atomic_flow':
            return self._execute_atomic_flow(session, real_order, step)
                
        return []

    def _execute_atomic_flow(self, session, order, step) -> List[Dict]:
        """
        [Fix] 处理原子操作流。
        关键点：必须将同类型的操作（如多个 modify_item）合并为一个 Tool Call。
        """
        # 1. 可行性检查 (All or Nothing)
        for sub in step['sub_intents']:
            if not self._check_intent_feasibility(session, order, sub):
                return [{"name": "transfer_to_human_agents", "arguments": {"summary": "Atomic request infeasible."}}]
        
        # 2. 收集所有需要的 Actions
        raw_actions = []
        for sub in step['sub_intents']:
            # 注意：这里调用 _execute_intent 会生成单独的 actions，我们需要后续合并
            # 为了防止 _execute_intent 内部产生副作用（如 transfer），我们需要确保它只返回纯操作
            sub_acts = self._execute_intent(session, order, sub)
            raw_actions.extend(sub_acts)
            
        # 3. Action Batching (合并)
        merged_actions = self._batch_tool_calls(raw_actions)
        return merged_actions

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
                # 稍微优化：去重 get_product_details? 暂时保留不去重，不影响逻辑
                batched.append(act)
                
        # 将合并后的操作转换回 Action Dict
        for name, batch_data in pending_batches.items():
            if batch_data['item_ids']: # 只有当收集到了 item_ids 才生成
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
            # 纯查询意图，通常 phase 2 已经做过 get_order_details，
            # 但为了严谨，这里返回空列表（代表不需要额外操作）或者再次查询
            return [] 
            
        return []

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
        
        # 确定支付方式 (用于补差价或退差价)
        payment_id = intent.get('payment_method_id') or self._get_original_payment_id(order)
        if payment_id == "original":
            payment_id = self._get_original_payment_id(order)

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
        
        # 确定支付方式
        payment_id = intent.get('payment_method_id') or self._get_original_payment_id(order)
        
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
        
        # 优先使用 Intent 指定的 (例如用户明确要求退到 Gift Card)
        # 否则回退到原始支付方式
        payment_id = intent.get('payment_method_id') or self._get_original_payment_id(order)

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
        target_item_id = intent_node.get('target_item_id')
        target_item_obj = next((i for i in order['items'] if i['item_id'] == target_item_id), None)
        if not target_item_obj: return None
        
        product_id = target_item_obj['product_id']
        constraints = intent_node.get('constraints', [])

        def solve_single_criteria(tags_list):
            # [Fix] 传入 tags_list 而不是 dict
            candidates = self.world.find_items_by_criteria(product_id, tags_list)
            
            valid_candidates = []
            for item in candidates:
                if not item['available']: continue
                if item['item_id'] == target_item_id: continue # 不能换成自己
                
                if self._check_constraints(item, target_item_obj, constraints):
                    valid_candidates.append(item)
            
            if len(valid_candidates) == 0: return None
            if len(valid_candidates) == 1: return valid_candidates[0]
            raise AmbiguousIntentError(f"Ambiguous intent for product {product_id}.")

        # Sequential Strategy
        if intent_node.get('strategy') == 'sequential':
            for pref in intent_node['preference_chain']:
                if pref['action'] == 'refund': continue
                # pref['tags'] 是 List[str]，符合 World V2 接口
                result = solve_single_criteria(pref['tags'])
                if result: return result
            return None
            
        # Standard Strategy
        else:
            # [Fix] 从 attribute_match 类型的 constraints 中提取 tags
            search_tags = self._extract_search_tags(constraints)
            return solve_single_criteria(search_tags)

    def _extract_search_tags(self, constraints: List[Dict]) -> List[str]:
        """[New] 从复杂约束中提取出用于 RetailWorld 检索的 Tags"""
        tags = []
        for c in constraints:
            if c['type'] == 'attribute_match' and c['operator'] == 'has_all':
                tags.extend(c['tags'])
        return tags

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