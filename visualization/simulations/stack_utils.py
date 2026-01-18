
from tau2.user.prompt_stack_user_simulator_v2.agenda_stack import AgendaStack as AgendaStackV2
from tau2.user.prompt_stack_user_simulator_v3.agenda_stack import AgendaStack as AgendaStackV3
from src.tau2.user.prompt_stack_user_simulator_tool_v0.agenda_stack import (
    AgendaStack as AgendaStackToolV0,
    PopTaskArgs as PopTaskArgsV0,
    PushTaskArgs as PushTaskArgsV0,
    ModifyTaskArgs as ModifyTaskArgsV0,
    WaitArgs as WaitArgsV0
)
from src.tau2.user.prompt_stack_user_simulator_tool_v1.agenda_stack import (
    AgendaStack as AgendaStackToolV1,
    PopTaskArgs as PopTaskArgsV1,
    PushTaskArgs as PushTaskArgsV1,
    ModifyTaskArgs as ModifyTaskArgsV1,
    WaitArgs as WaitArgsV1,
    ThinkArgs as ThinkArgsV1
)

# =============================================================================
# 辅助函数：预计算 Stack 状态
# =============================================================================

def calculate_stack_states(stack_version, simulation, task_data):
    """
    遍历 Simulation 中的所有消息，回放 Stack 操作，
    返回一个 Dict: { message_index: {'before': str, 'after': str} }
    """
    messages = simulation.get('messages', [])
    if not messages:
        return {}

    # 1. 简单判断是否基于 Stack (检查是否有 stack_operations)
    is_stack_based = False
    for msg in messages:
        if msg.get('stack_operations'):
            is_stack_based = True
            break
    
    if not is_stack_based:
        return {}

    # 2. 初始化 AgendaStack
    # 尝试从 user_goal_state 或 user_scenario 中获取 primary_objectives/tasks
    user_scenario = task_data.get('user_scenario', {})
    
    # 兼容不同版本的数据结构路径
    primary_objectives = []
    
    try:
        if stack_version == "v2":
            primary_objectives = user_scenario['user_goal_state'].get('primary_objectives', [])
            agenda = AgendaStackV2(primary_objectives)
        elif stack_version == "v3":
            primary_objectives = user_scenario['user_goal_state_v1'].get('tasks', [])
            agenda = AgendaStackV3(primary_objectives)
        elif stack_version == "tool_v0":
            primary_objectives = user_scenario['user_goal_state_v1'].get('tasks', [])
            agenda = AgendaStackToolV0(primary_objectives)
        elif stack_version == "tool_v1":
            primary_objectives = user_scenario['user_goal_state_v1'].get('tasks', [])
            agenda = AgendaStackToolV1(primary_objectives)
        else:
            print(f"Unsupported stack_version: {stack_version}")
            return {}
    except Exception as e:
        print(f"Stack initialization error: {e}")
        return {}

    state_map = {}

    # 3. 模拟回放
    for idx, msg in enumerate(messages):
        # 记录操作前的状态
        state_before = agenda.get_view()
        
        # 仅 User 消息会触发 Stack 变更
        if msg['role'] == 'user':
            ops_data = msg.get('stack_operations')
            if ops_data and isinstance(ops_data, dict) and 'operations' in ops_data:
                try:
                    # v2/v3 使用 execute_operation 方法，接受 [{"op": "POP"}, ...] 格式
                    # tool_v0/tool_v1 使用工具调用，operations 格式为 [{"op": "pop_task", "args": {...}}, ...]
                    if stack_version in ["tool_v0", "tool_v1"]:
                        # 工具调用方式：直接调用方法
                        for op in ops_data['operations']:
                            op_name = op.get('op', '')
                            op_args = op.get('args', {})
                            
                            # tool_v1 可能有 think 工具，跳过它（不改变栈状态）
                            if op_name == 'think':
                                continue
                            
                            # 根据操作类型调用对应方法
                            if op_name == 'pop_task':
                                args_model = PopTaskArgsV0 if stack_version == "tool_v0" else PopTaskArgsV1
                                agenda.pop_task(args_model(**op_args))
                            elif op_name == 'push_task':
                                args_model = PushTaskArgsV0 if stack_version == "tool_v0" else PushTaskArgsV1
                                agenda.push_task(args_model(**op_args))
                            elif op_name == 'modify_top_task':
                                args_model = ModifyTaskArgsV0 if stack_version == "tool_v0" else ModifyTaskArgsV1
                                agenda.modify_top_task(args_model(**op_args))
                            elif op_name == 'wait':
                                args_model = WaitArgsV0 if stack_version == "tool_v0" else WaitArgsV1
                                agenda.wait(args_model(**op_args))
                    else:
                        # v2/v3 使用 execute_operation
                        agenda.execute_operation(ops_data['operations'])
                except Exception as e:
                    # 如果模拟执行出错 (例如数据不一致)，记录错误但不中断
                    print(f"Stack execution error at idx {idx}: {e}")
                    pass
        
        # 记录操作后的状态
        state_after = agenda.get_view()
        
        state_map[idx] = {
            'before': state_before,
            'after': state_after
        }
        
    return state_map
