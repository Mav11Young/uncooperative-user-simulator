import json
import copy
from typing import List, Dict, Optional, Any

class AgendaStack:
    def __init__(self, primary_objectives: List[Dict[str, Any]] = None):
        """
        初始化 Agenda Stack。
        
        Args:
            primary_objectives: 来自 User Goal JSON 的 "primary_objectives" 列表。
                                格式: [{"task": "...", "requirements": "..."}]
        """
        # 使用深拷贝防止修改原始数据
        # Stack[0] 是栈顶，即当前必须立刻关注的任务
        self.stack = copy.deepcopy(primary_objectives) if primary_objectives else []
        
        # 记录已完成/弹出的任务 (用于 Debug 或 Context 补充)
        self.completed_history = []

    def get_view(self) -> str:
        """
        生成给 LLM 阅读的 JSON 视图。
        通常放入 Prompt 的 {{current_stack_json}} 插槽中。
        """
        if not self.stack:
            return "[] (All tasks completed)"
        return json.dumps(self.stack, indent=2, ensure_ascii=False)

    def peek(self) -> Optional[Dict]:
        """查看栈顶任务"""
        return self.stack[0] if self.stack else None

    def execute_operation(self, op_json: Dict[str, Any]) -> str:
        """
        执行原子操作，更新栈状态。
        
        Args:
            op_json: 模型预测出的 Action JSON。
                     格式: {"op": "OP_NAME", "data": {...}}
        
        Returns:
            str: 执行结果描述 (用于 Logging 或 Feedback)
        """
        # 1. 提取操作类型和数据载荷
        op_type = op_json.get("op", "").upper()
        payload = op_json.get("data", {})

        # 2. 安全检查：如果栈为空，某些操作是非法的
        if self.is_empty() and op_type in ["POP", "MODIFY", "WAIT"]:
            return f"Warning: Attempted {op_type} on an empty stack. No action taken."

        # 3. 分发逻辑
        if op_type == "WAIT":
            # 保持现状 (Thinking: Agent 正在处理，或者我正在回答问题)
            return "Stack Unchanged (Waiting/Engaging)"

        elif op_type == "POP":
            # 任务完成或放弃
            removed_task = self.stack.pop(0)
            self.completed_history.append(removed_task)
            return f"Popped Task: '{removed_task.get('task')}'"

        elif op_type == "MODIFY":
            # 修改当前栈顶任务的参数 (例如: 妥协要求，或者补充细节)
            current_task = self.stack[0]
            
            # 使用 update 进行增量修改 (只修改 payload 里有的字段)
            # 例如 payload 只包含 {"requirements": "新的要求"}，则 task 字段不变
            changes = []
            for k, v in payload.items():
                if k in current_task and current_task[k] != v:
                    changes.append(f"{k}: '{current_task[k]}' -> '{v}'")
                current_task[k] = v
            
            change_log = ", ".join(changes) if changes else "No effective changes"
            return f"Modified Top Task: {change_log}"

        elif op_type == "PUSH_TOP":
            # 插队 (高优先级) - 对应 'Condition Triggered' 或 'Interrupt'
            # 这里的 payload 应该是一个完整的 Task 对象
            if not payload.get("task"):
                return "Error: PUSH_TOP requires a 'task' field in data."
            
            self.stack.insert(0, payload)
            return f"Pushed Urgent Task to Top: '{payload.get('task')}'"

        elif op_type == "APPEND":
            # 追加 (低优先级) - 对应 'Add new goal'
            if not payload.get("task"):
                return "Error: APPEND requires a 'task' field in data."
            
            self.stack.append(payload)
            return f"Appended Task to Bottom: '{payload.get('task')}'"
            
        elif op_type == "INVALID":
            # 模型的标注结果显示上一轮对话不合逻辑
            return "Error: Model marked operation as INVALID."

        else:
            return f"Error: Unknown Operation '{op_type}'"

    def is_empty(self):
        return len(self.stack) == 0