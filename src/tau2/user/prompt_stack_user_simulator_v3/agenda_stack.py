import json
import copy
from typing import List, Dict, Optional, Any, Union

# --- 新增: 自定义异常类，方便上层精确捕获 ---
class AgendaStackError(Exception):
    """AgendaStack 操作相关的基类异常"""
    pass

class InvalidOperationError(AgendaStackError):
    """操作符无效或数据格式错误"""
    pass

class StackStateError(AgendaStackError):
    """栈状态不满足操作条件 (如对空栈 POP)"""
    pass

class AgendaStack:
    def __init__(self, primary_objectives: List[Dict[str, Any]] = None):
        # ... (保持原有的初始化逻辑) ...
        self.stack = copy.deepcopy(primary_objectives) if primary_objectives else []
        
        bye_task = {
            "task": "End Conversation",
            "type": "main task",
            "requirements": "Say goodbye/terminate when all other tasks are done."
        }
        self.stack.append(bye_task)
        self.completed_history = []

    def get_view(self) -> str:
        if not self.stack:
            return "[] (All tasks completed)"
        return json.dumps(self.stack, indent=2, ensure_ascii=False)

    def execute_operation(self, ops_input: Union[Dict, List[Dict]]) -> str:
        """
        执行操作。
        成功：返回执行日志字符串。
        失败：抛出 AgendaStackError 或其子类异常。
        """
        if isinstance(ops_input, dict):
            ops_list = [ops_input]
        elif isinstance(ops_input, list):
            ops_list = ops_input
        else:
            raise InvalidOperationError(f"Invalid input format: {type(ops_input)}")

        logs = []
        
        # 逐个执行操作
        for i, op_json in enumerate(ops_list):
            try:
                step_log = self._execute_single_op(op_json)
                logs.append(f"[Step {i+1}] {step_log}")
            except AgendaStackError as e:
                # 捕获内部抛出的具体错误，并向上抛出，中断整个链条
                # 注意：这里中断意味着如果是一个 list，中间出错会导致后续不执行
                # 配合上层的 deepcopy 重试机制，这正是我们想要的（原子性）
                raise e
            
        return "; ".join(logs)

    def _execute_single_op(self, op_json: Dict[str, Any]) -> str:
        """内部方法：执行单个原子操作，出错直接 Raise"""
        op_type = op_json.get("op", "").upper()
        payload = op_json.get("data", {})

        if op_type == "WAIT":
            return "Waited"

        elif op_type == "POP":
            if self.is_empty():
                raise StackStateError("Attempted POP on empty stack.")
            
            removed_task = self.stack.pop(0)
            self.completed_history.append(removed_task)
            return f"Popped: '{removed_task.get('task')}'"

        elif op_type == "MODIFY":
            if self.is_empty():
                raise StackStateError("Attempted MODIFY on empty stack.")
            
            current_task = self.stack[0]
            changes = []
            for k, v in payload.items():
                # 简单的 diff 记录
                if k in current_task and current_task[k] != v:
                    changes.append(f"{k} updated")
                current_task[k] = v
            
            if not changes:
                return "Modified Top: No changes detected"
            return f"Modified Top: {', '.join(changes)}"

        elif op_type == "PUSH_TOP":
            if not payload.get("task"):
                raise InvalidOperationError("PUSH_TOP requires 'task' field in data.")
            self.stack.insert(0, payload)
            return f"Pushed Top: '{payload.get('task')}'"

        # elif op_type == "APPEND":
        #     if not payload.get("task"):
        #         raise InvalidOperationError("APPEND requires 'task' field in data.")
                
        #     # 保持 "End Conversation" 在最后
        #     if len(self.stack) > 0 and self.stack[-1].get("task") == "End Conversation":
        #         self.stack.insert(len(self.stack)-1, payload)
        #         return f"Appended (before Bye): '{payload.get('task')}'"
        #     else:
        #         self.stack.append(payload)
        #         return f"Appended: '{payload.get('task')}'"
        
        else:
            # 遇到未知指令，直接报错，触发 Retry
            raise InvalidOperationError(f"Unknown Op: {op_type}")

    def is_empty(self):
        return len(self.stack) == 0

    def get_stack_len(self):
        return len(self.stack)