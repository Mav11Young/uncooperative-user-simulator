from typing import Optional, Tuple, Any, Dict, List, Union
import json
import copy
from loguru import logger
import re

# 引入 Pydantic 模型 (需确保路径正确)
from src.tau2.user.prompt_stack_user_simulator_tool_v2.agenda_stack import (
    AgendaStack, 
    AgendaStackError,
    PopTaskArgs, PushTaskArgs, ModifyTaskArgs, WaitArgs, ThinkArgs
)
from src.tau2.user.prompt_stack_user_simulator_tool_v2.prompts import STACK_UPDATE_PROMPT, USER_NLG_PROMPT

from tau2.data_model.message import (
    Message,
    MultiToolMessage,
    SystemMessage,
    ToolCall,
    UserMessage,
    ToolMessage,
    AssistantMessage 
)
from tau2.user.base import UserState
from tau2.user.user_simulator import UserSimulator
from tau2.utils.llm_utils import generate


class SimpleTool:
    """
    A simple wrapper to satisfy the interface expected by _generate_with_vllm.
    It expects objects that have an 'openai_schema' attribute.
    """
    def __init__(self, name: str, func, args_model):
        self.name = name
        self.func = func
        self.args_model = args_model
    
    @property
    def openai_schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.func.__doc__.strip() if self.func.__doc__ else "Update agenda stack.",
                "parameters": self.args_model.model_json_schema(),
            },
        }

# --- Helper to create the tool list ---
def get_agenda_tools_objects() -> List[SimpleTool]:
    """
    Generate the list of tool objects compatible with the generator.
    """
    # 这里我们只做声明，具体的 self.agenda 绑定在执行时动态处理
    return [
        SimpleTool("think", AgendaStack.think, ThinkArgs),
        SimpleTool("pop_task", AgendaStack.pop_task, PopTaskArgs),
        SimpleTool("push_task", AgendaStack.push_task, PushTaskArgs),
        SimpleTool("modify_top_task", AgendaStack.modify_top_task, ModifyTaskArgs),
        SimpleTool("wait", AgendaStack.wait, WaitArgs),
    ]

def reformulate_messages(messages: list[Message]) -> list[Message]:
    """Refomulate messages for prompt context."""
    reformulated = []
    for msg in messages:
        if isinstance(msg, (UserMessage, AssistantMessage)) and msg.content:
            reformulated.append(f"{msg.role.capitalize()}: {msg.content}")
    return reformulated

def parse_llm_output(raw_output: str, target_tag: str) -> Tuple[str, str]:
    """
    通用解析函数：
    1. 提取 <reason> 内容。
    2. 提取 <target_tag> 内容。
    3. 如果找不到 <target_tag>，则尝试从 raw_output 中剔除 <reason> 后作为结果返回。
    """
    if not raw_output:
        return "", ""

    raw_output = raw_output.strip()

    # 1. 提取 Reasoning (Think)
    # 使用非贪婪匹配 .*? 配合 DOTALL
    think_pattern = r'<reason>(.*?)(?:</reason>|$)' 
    think_match = re.search(think_pattern, raw_output, re.DOTALL | re.IGNORECASE)
    reasoning = think_match.group(1).strip() if think_match else ""

    # 2. 提取 Target Content (Action or Response)
    # 策略 A: 尝试匹配 <tag>...</tag> 或 <tag>...EOF
    # (?:</{target_tag}>|$) 表示匹配结束标签 或者 字符串末尾
    tag_pattern = f"<{target_tag}>(.*?)(?:</{target_tag}>|$)"
    content_match = re.search(tag_pattern, raw_output, re.DOTALL | re.IGNORECASE)

    if content_match:
        content = content_match.group(1).strip()
    else:
        # 策略 B: Fallback
        # 如果找不到目标标签，不要直接返回 raw_output，因为那里面包含 <reason>。我们应该把 <reason>...</reason> 替换为空，剩下的通常就是回复内容
        
        # 移除完整的 <reason>...</reason>
        cleaned_text = re.sub(r'<reason>.*?</reason>', '', raw_output, flags=re.DOTALL | re.IGNORECASE)
        # 移除可能没闭合的 <reason>...
        cleaned_text = re.sub(r'<reason>.*', '', cleaned_text, flags=re.DOTALL | re.IGNORECASE)
        cleaned_text = cleaned_text.replace(f"<{target_tag}>", "").replace(f"</{target_tag}>", "")
        
        content = cleaned_text.strip()

    return reasoning, content


class PromptStackUserSimulatorToolV2(UserSimulator):
    """
    V3: Native Tool-Use based Simulator.
    Merges State Tracking and NLG into a single generic loop using OpenAI Function Calling.
    """

    def __init__(
        self,
        tools: Optional[list] = None, 
        instructions: Optional[Any] = None,
        user_goal_state: Optional[dict] = None,
        user_llm: Optional[str] = None,
        user_llm_args: Optional[dict] = None
    ):
        super().__init__(
            tools=tools,
            instructions=instructions,
            llm=user_llm,
            llm_args=user_llm_args or {},
        )
        self.user_goal_state = user_goal_state
        self.agenda = AgendaStack(self.user_goal_state.get("tasks", []))
        self.stack_tools_objects = get_agenda_tools_objects()

    # --------- Initialization ---------

    def get_init_state(self, message_history: Optional[list] = None) -> UserState:
        base_state = super().get_init_state(message_history=message_history)
        base_state.user_state_dict = {
            "stack_history": []
        }
        return base_state

    # --------- Helper Methods for Formatting ---------
    
    def _format_user_goal_context(self) -> str:
        """
        从 instructions 构建 User Goal Context 文本格式
        """
        if self.instructions is None:
            return ""
        
        # 如果 instructions 是 StructuredUserInstructions，使用其 __str__ 方法
        if hasattr(self.instructions, '__str__'):
            return str(self.instructions)
        
        # 否则直接返回字符串
        return str(self.instructions) if isinstance(self.instructions, str) else ""
    

# --------- Main Pipeline ---------

    def generate_next_message(
        self, message: Any, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        
        # 1. Update History with Agent Message
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)
            
        text_history = "\n".join(reformulate_messages(state.messages[:-1]))
        last_agent_content = getattr(message, "content", "")

        # --- Stage 1: Update Stack (Reasoning & Action) ---
        cost_s1, stack_operations = self._stage_1_update_stack(
            text_history, last_agent_content
        )

        # --- Stage 2: Generate Response (NLG) ---
        user_message, response_generation = self._stage_2_nlg(
            text_history, last_agent_content
        )

        # Combine costs and logs
        user_message.cost += cost_s1
        user_message.stack_operations = stack_operations
        user_message.response_generation = response_generation
        
        state.messages.append(user_message)
        return user_message, state

    # --------- Stage 1: Stack Update Logic ---------

    def _stage_1_update_stack(
        self, history_str: str, last_agent_msg: str, max_retries: int = 3
    ) -> Tuple[float, Dict]:
        """
        Execute Stage 1: Call LLM with tools to update the Agenda Stack.
        Uses transactional logic: All operations in one turn must succeed, or we retry.
        """
        
        # 构建新格式的输入
        user_goal_context = self._format_user_goal_context()
        user_profile = self.user_goal_state.get("user_profile", {}) if self.user_goal_state else {}
        extracted_user_profiles = json.dumps(user_profile, indent=2, ensure_ascii=False)
        
        base_prompt = STACK_UPDATE_PROMPT.replace(
            "{{input_user_goal_context}}", user_goal_context).replace(
            "{{input_extracted_user_profiles}}", extracted_user_profiles).replace(
            "{{input_conversation_history}}", history_str).replace(
            "{{input_agent_message}}", last_agent_msg
        )

        total_cost = 0.0
        final_info = {}
        failed_attempts = 0  # Track number of failed tool call attempts

        for attempt in range(max_retries):
            # 动态插入当前 Stack 状态
            current_prompt = base_prompt.replace(
                "{{input_current_stack_json}}", self.agenda.get_view()
            )
            
            # 如果是重试，追加提示
            if attempt > 0:
                current_prompt += f"\n\n[System Note]: Previous attempt failed to execute valid stack operations. Please analyze carefully and use the correct tools."

            messages = [UserMessage(role="user", content=current_prompt)]

            # Call LLM with Tools
            assistant_msg = generate(
                model=self.llm,
                messages=messages,
                tools=self.stack_tools_objects, # 传入工具
                role="user", # 模拟器扮演 User
                **self.llm_args,
            )
            total_cost += getattr(assistant_msg, "cost", 0.0)

            # === Transactional Execution Logic ===
            try:
                tool_calls = assistant_msg.tool_calls
                # 情况 A: 模型没有调用任何工具 (可能是直接输出了文字，或者出错)
                # 这种情况下，我们视作 "WAIT" 或者这是一种失败？
                # 如果 Prompt 强制要求输出操作，这里应该视为失败或默认 WAIT。
                # 假设我们宽容处理：如果没有 ToolCall，视作 WAIT。
                if not tool_calls:
                    logger.warning(f"[Stage 1] No tool calls detected in attempt {attempt+1}. Assuming WAIT.")
                    # 也可以选择 continue 进行 retry，取决于你 Prompt 的严格程度
                    final_info = {
                        "reasoning": "No think tool called.",
                        "operations": [],
                        "logs": ["No tool calls - Implicit WAIT"],
                        "raw_output": assistant_msg.content,
                        "failed_attempts": failed_attempts
                    }
                    break

                # 情况 B: 有工具调用，开始事务性执行
                # 1. 创建临时栈
                temp_agenda = copy.deepcopy(self.agenda)
                execution_logs = []
                operations_data = []
                extracted_thoughts = []

                # 2. 逐个执行 (Batch Execution)
                for tc in tool_calls:
                    func_name = tc.name
                    args = tc.arguments
                    
                    # 处理 Think 工具
                    if func_name == "think":
                        thought_content = args.get("thought", "")
                        extracted_thoughts.append(thought_content)
                        # think 工具本身对 stack 无影响，但可以执行一下以验证参数格式
                        self._execute_tool_on_instance(temp_agenda, func_name, args)
                        continue
                    
                    operations_data.append({"op": func_name, "args": args})
                    log = self._execute_tool_on_instance(temp_agenda, func_name, args)
                    execution_logs.append(log)
                
                # 3. 如果循环走完没有抛出异常，说明全部合法 -> Commit
                self.agenda = temp_agenda
                
                final_info = {
                    "reasoning": "\n".join(extracted_thoughts) if extracted_thoughts else "No reasoning provided.",
                    "operations": operations_data,
                    "logs": execution_logs,
                    "raw_output": assistant_msg.content,
                    "attempts": attempt + 1,
                    "failed_attempts": failed_attempts
                }
                break # 成功，退出重试循环

            except (AgendaStackError, ValueError, Exception) as e:
                logger.warning(f"[Stage 1] Transaction failed (Attempt {attempt+1}): {e}")
                # 事务回滚：self.agenda 保持不变
                failed_attempts += 1  # Increment failure counter
                failed_reasoning = "\n".join(extracted_thoughts) if 'extracted_thoughts' in locals() else ""
                if attempt == max_retries - 1:
                    logger.error("[Stage 1] All retries failed. Stack unchanged.")
                    final_info = {
                        "reasoning": failed_reasoning,
                        "error": str(e),
                        "raw_output": assistant_msg.content,
                        "status": "Failed",
                        "failed_attempts": failed_attempts
                    }

        return total_cost, final_info

    # --------- Stage 2: NLG Logic ---------

    def _stage_2_nlg(
        self, history_str: str, last_agent_msg: str
    ) -> Tuple[float, UserMessage, Dict]:
        """
        Execute Stage 2: Generate natural language response based on the UPDATED stack.
        """
        # 构建新格式的输入
        user_goal_context = self._format_user_goal_context()
        user_profile = self.user_goal_state.get("user_profile", {}) if self.user_goal_state else {}
        extracted_user_profiles = json.dumps(user_profile, indent=2, ensure_ascii=False)
        
        # 构建 NLG Prompt (使用更新后的 Stack)
        nlg_prompt = USER_NLG_PROMPT.replace(
            "{{input_user_goal_context}}", user_goal_context).replace(
            "{{input_extracted_user_profiles}}", extracted_user_profiles).replace(
            "{{input_conversation_history}}", history_str).replace(
            "{{input_agent_message}}", last_agent_msg).replace(
            "{{input_updated_stack_json}}", self.agenda.get_view()
        )

        messages = [UserMessage(role="user", content=nlg_prompt)]

        assistant_msg = generate(
            model=self.llm,
            messages=messages,
            tools=None,
            role="user",
            **self.llm_args,
        )
        raw_output = assistant_msg.content or ""
        
        try:
            reasoning, user_response = parse_llm_output(raw_output, "response")
            
            if not user_response:
                logger.warning("[NLG] Empty response extracted, fallback to raw output (cleaned).")
                user_response = raw_output # 极端情况 fallback
            
            response_generation = {
                "reasoning": reasoning,
                "response": user_response,
                "raw_output": raw_output
            }
        except Exception as e:
            logger.error(f"[NLG] Failed to parse response: {e}")
            user_response = raw_output
            response_generation = {
                "reasoning": reasoning if 'reasoning' in locals() else "",
                "response": user_response,
                "raw_output": raw_output
                }

        if self.agenda.get_stack_len() > 1:
            user_response = user_response.replace("###STOP###", "")

        return UserMessage(
            role="user",
            content=user_response,
            cost=getattr(assistant_msg, "cost", 0.0),
            usage=getattr(assistant_msg, "usage", None),
            raw_data=getattr(assistant_msg, "raw_data", None),
        ), response_generation


    # --------- Helper: Tool Execution ---------

    def _execute_tool_on_instance(self, stack_instance: AgendaStack, func_name: str, args: dict) -> str:
        """
        在指定的 stack 实例上执行工具。用于 Stage 1 的事务性检查。
        """
        method_map = {
            "think": (stack_instance.think, ThinkArgs),
            "pop_task": (stack_instance.pop_task, PopTaskArgs),
            "push_task": (stack_instance.push_task, PushTaskArgs),
            "modify_top_task": (stack_instance.modify_top_task, ModifyTaskArgs),
            "wait": (stack_instance.wait, WaitArgs),
        }
        
        if func_name not in method_map:
            raise ValueError(f"Unknown tool function: {func_name}")
            
        method, args_model = method_map[func_name]
        
        try:
            validated_args = args_model(**args)
        except Exception as e:
            raise ValueError(f"Argument validation failed for {func_name}: {e}")
        
        # 执行
        return method(validated_args)