import json
import copy
from typing import List, Dict, Any, Optional, Literal, Type, Union
from pydantic import BaseModel, Field


# --- 1. 定义一个基类，包含 thought 字段 ---
class BaseStackToolArgs(BaseModel):
    thought: str = Field(
        ..., 
        description="MANDATORY. The step-by-step reasoning logic used to decide this action. "
                    "Must include: 1. Checklist Verification (if Main Task). "
                    "2. Trigger/Policy Checks. 3. Why this tool is the correct choice."
    )

# --- 2. 让所有具体的操作参数继承这个基类 ---

class PopTaskArgs(BaseStackToolArgs):
    reason: Optional[str] = Field(None, description="Optional reason for popping (e.g., 'Agent confirmed').")

class PushTaskArgs(BaseStackToolArgs):
    task: str = Field(..., description="The short description of the task goal.")
    type: Literal["sub task", "main task"] = Field(..., description="'sub task' or 'main task'.")
    requirements: str = Field(..., description="Specific constraints or details.")

class ModifyTaskArgs(BaseStackToolArgs):
    task: Optional[str] = Field(None, description="Optional new name.")
    requirements: str = Field(..., description="The UPDATED requirements string.")

class WaitArgs(BaseStackToolArgs):
    reason: Optional[str] = Field(None, description="Why we are waiting.")
    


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
        self.stack = copy.deepcopy(primary_objectives) if primary_objectives else []
        
        # 初始化的 "End Conversation" 任务
        bye_task = {
            "task": "End Conversation",
            "type": "main task",
            "requirements": "Say goodbye/terminate when all other tasks are done."
        }
        self.stack.append(bye_task)
        self.completed_history = []

    # --- 辅助方法 ---
    def get_view(self) -> str:
        if not self.stack:
            return "[] (All tasks completed)"
        return json.dumps(self.stack, indent=2, ensure_ascii=False)

    def is_empty(self):
        return len(self.stack) == 0
    
    def get_stack_len(self):
        return len(self.stack)

    # --- 工具方法 (原子的栈操作) ---
    
    def pop_task(self, args: PopTaskArgs) -> str:
        """
        Removes the CURRENT TOP task from the stack.
        
        CRITICAL RULES:
        1. Only POP if the Agent has EXPLICITLY confirmed execution (e.g., 'I have processed...', 'Refund complete').
        2. DO NOT POP if the agent merely asks a question or asks for confirmation.
        3. If 'main task', ensure ALL sub-requirements in the description are met.
        """
        if self.is_empty():
            raise AgendaStackError("Attempted POP on empty stack.")
        
        removed_task = self.stack.pop(0)
        self.completed_history.append(removed_task)
        return f"Stack Update: POPPED '{removed_task.get('task')}'. Reason: {args.reason or 'Task Completed'}"

    def push_task(self, args: PushTaskArgs) -> str:
        """
        Adds a new task to the TOP of the stack (Interrupt/Sub-task).
        
        Use this for:
        1. Clarification: Agent asks for info (Email, Zip).
        2. Decomposition: Breaking a complex task into steps.
        3. Condition Trigger: Reacting to an immediate constraint (e.g., 'If asked to confirm, PUSH think_and_confirm').
        """
        new_task = args.model_dump()
        self.stack.insert(0, new_task)
        return f"Stack Update: PUSHED '{new_task.get('task')}' to TOP."

    def modify_top_task(self, args: ModifyTaskArgs) -> str:
        """
        Updates the constraints/requirements of the CURRENT TOP task.
        
        Use this when:
        1. Compromise: User accepts a fallback (e.g., 'No RGB' -> 'No Backlight').
        2. Correction: User corrects a detail in the current goal.
        """
        if self.is_empty():
            raise AgendaStackError("Attempted MODIFY on empty stack.")
            
        current_task = self.stack[0]
        changes = []
        
        if args.task and args.task != current_task.get("task"):
            changes.append(f"Name changed to '{args.task}'")
            current_task["task"] = args.task
            
        if args.requirements and args.requirements != current_task.get("requirements"):
            changes.append("Requirements updated")
            current_task["requirements"] = args.requirements
            
        return f"Stack Update: MODIFIED Top Task. ({', '.join(changes)})"


    def wait(self, args: WaitArgs) -> str:
        """
        Do nothing to the stack. Use this when the Agent is processing the current task normally.
        This confirms you have checked the stack and decided no changes are needed.
        """
        return f"Stack Update: WAIT. Focused on '{self.stack[0].get('task') if self.stack else 'None'}'."
    

def get_function_schema(func, args_model: Type[BaseModel]) -> dict:
    """
    Auto-generates OpenAI function schema from a Python method and its Pydantic model.
    """
    return {
        "type": "function",
        "function": {
            "name": func.__name__,
            "description": func.__doc__.strip(), # 提取 docstring 作为 description
            "parameters": args_model.model_json_schema() # 提取 Pydantic schema
        }
    }

# 可以在 AgendaStack 类中添加一个方法来导出所有工具
def get_agenda_tools() -> List[dict]:
    # 这里我们手动映射一下函数和参数模型，也可以写装饰器自动收集
    return [
        get_function_schema(AgendaStack.pop_task, PopTaskArgs),
        get_function_schema(AgendaStack.push_task, PushTaskArgs),
        get_function_schema(AgendaStack.modify_top_task, ModifyTaskArgs),
        get_function_schema(AgendaStack.wait, WaitArgs),
    ]