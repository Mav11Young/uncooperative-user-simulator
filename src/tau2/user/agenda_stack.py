import json
import copy
from typing import List, Dict, Optional, Any, Union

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
        
        bye_task = {
            "task": "End Conversation",
            "requirements": "Say goodbye/terminate when all other tasks are done."
        }
        self.stack.append(bye_task)
        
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
    
    def execute_operation(self, ops_input: Union[Dict, List[Dict]]) -> str:
        """
        执行操作，支持单个 Dict 或 Dict 列表。
        按顺序执行。
        """
        # --- 修改点 2: 统一转为 List 处理 ---
        if isinstance(ops_input, dict):
            ops_list = [ops_input]
        elif isinstance(ops_input, list):
            ops_list = ops_input
        else:
            return f"Error: Invalid input format {type(ops_input)}"

        logs = []
        
        for i, op_json in enumerate(ops_list):
            step_log = self._execute_single_op(op_json)
            logs.append(f"[Step {i+1}] {step_log}")
            
        return "; ".join(logs)

    def _execute_single_op(self, op_json: Dict[str, Any]) -> str:
        """内部方法：执行单个原子操作"""
        op_type = op_json.get("op", "").upper()
        payload = op_json.get("data", {})

        # 安全检查
        if self.is_empty() and op_type in ["POP", "MODIFY", "WAIT"]:
             return f"Warning: Attempted {op_type} on empty stack."

        if op_type == "WAIT":
            return "Waited"

        elif op_type == "POP":
            removed_task = self.stack.pop(0)
            self.completed_history.append(removed_task)
            return f"Popped: '{removed_task.get('task')}'"

        elif op_type == "MODIFY":
            if not self.stack: return "Error: Stack Empty"
            current_task = self.stack[0]
            changes = []
            for k, v in payload.items():
                if k in current_task and current_task[k] != v:
                    changes.append(f"{k} updated")
                current_task[k] = v
            return f"Modified Top: {', '.join(changes) if changes else 'No change'}"

        elif op_type == "PUSH_TOP":
            if not payload.get("task"): return "Error: No task data"
            self.stack.insert(0, payload)
            return f"Pushed Top: '{payload.get('task')}'"

        elif op_type == "APPEND":
            # 注意：APPEND 应该插入到 "Bye" 任务之前，还是之后？
            # 逻辑上 "Bye" 永远是最后一个。所以 APPEND 应该插入到倒数第二的位置？
            # 或者为了简单，直接 append 到最后，把 Bye 挤上去？
            # 通常 APPEND 是加到队尾。为了保持 Bye 在最后，我们插入到 len-1 的位置
            if len(self.stack) > 0 and self.stack[-1].get("task") == "End Conversation":
                self.stack.insert(len(self.stack)-1, payload)
                return f"Appended (before Bye): '{payload.get('task')}'"
            else:
                self.stack.append(payload)
                return f"Appended: '{payload.get('task')}'"
        
        elif op_type == "INVALID":
            return "Marked INVALID"

        return f"Unknown Op: {op_type}"

    def is_empty(self):
        return len(self.stack) == 0