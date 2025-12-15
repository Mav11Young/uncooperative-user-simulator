from typing import Optional, Tuple, Any, Dict
import json
import re
from loguru import logger

from tau2.data_model.message import (
    Message,
    MultiToolMessage,
    SystemMessage,
    ToolCall,
    UserMessage,
    ToolMessage
)
from tau2.data_model.tasks import UserInstructions
from tau2.environment.tool import Tool
from tau2.user.base import (
    OUT_OF_SCOPE,
    STOP,
    TRANSFER,
    BaseUser,
    UserState,
    ValidUserInputMessage,
    is_valid_user_history_message,
)
from tau2.utils import DATA_DIR
from tau2.utils.llm_utils import generate

from tau2.user.user_simulator import UserSimulator
from tau2.user.agenda_stack import AgendaStack
from tau2.user.prompts import STACK_UPDATE_PROMPT, USER_NLG_PROMPT

GLOBAL_USER_SIM_GUIDELINES_DIR = DATA_DIR / "tau2" / "user_simulator"


GLOBAL_USER_SIM_GUIDELINES_PATH = (
    GLOBAL_USER_SIM_GUIDELINES_DIR / "simulation_guidelines.md"
)

GLOBAL_USER_SIM_GUIDELINES_PATH_TOOLS = (
    GLOBAL_USER_SIM_GUIDELINES_DIR / "simulation_guidelines_tools.md"
)


def get_global_user_sim_guidelines(use_tools: bool = False) -> str:
    """
    Get the global user simulator guidelines.

    Args:
        use_tools: Whether to use the tools guidelines.

    Returns:
        The global user simulator guidelines.
    """
    if use_tools:
        with open(GLOBAL_USER_SIM_GUIDELINES_PATH_TOOLS, "r") as fp:
            user_sim_guidelines = fp.read()
    else:
        with open(GLOBAL_USER_SIM_GUIDELINES_PATH, "r") as fp:
            user_sim_guidelines = fp.read()
    return user_sim_guidelines

def reformulate_messages(messages: list[Message]) -> list[Message]:
    reformulated_messages = []
    for msg in messages:
        if is_valid_user_history_message(msg) and not isinstance(msg, ToolMessage):
            reformulated_messages.append(f"{msg.role.capitalize()}: {msg.content}")
    return reformulated_messages

class PromptStackUserSimulator(UserSimulator):
    """
    User simulator implemented as a composition of:
    - A State Tracker (LLM) that outputs stack operations.
    - A Python-based Stack Manager that updates the state.
    - A User Simulator (LLM) that generates response based on the updated stack.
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
            llm=user_llm, # Base class uses this, but we override flow
            llm_args=user_llm_args or {},
        )
        self.user_goal_state = user_goal_state
        self.agenda = AgendaStack(self.user_goal_state.get("primary_objectives", []))
        
        self.user_llm = user_llm
        self.user_llm_args = user_llm_args or {}

    # --------- Initialization ---------

    def get_init_state(self, message_history: Optional[list] = None) -> UserState:
        """Initialize UserState with the AgendaStack."""
        base_state = super().get_init_state(message_history=message_history)
        base_state.user_state_dict = {
            "stack_data": self.agenda.stack,
            "history_completed": []
        }
        
        return base_state

    # --------- Step 1: State Tracker (LLM + Logic) ---------

    def _update_user_state_dict(
        self,
        state: UserState,
        last_agent_message: Any,
    ) -> float:
        """
        1. 重建 AgendaStack 对象。
        2. 调用 LLM 获取 Operations。
        3. 执行 Operations 更新 Stack。
        4. 保存回 state.user_state_dict。
        """
        # A. 恢复 Python 对象
        # print(state.messages)
        # print(reformulate_messages(state.messages[:-1]))
        # print(last_agent_message)
        # exit(0)
        
        last_agent_msg_content = getattr(last_agent_message, "content", "")
        text_history = "\n".join(reformulate_messages(state.messages[:-1]))
        if not text_history.strip():
            text_history = "No prior conversation."

        user_prompt_str = STACK_UPDATE_PROMPT.replace(
            "{{input_user_goal_json}}", json.dumps(self.user_goal_state, indent=2, ensure_ascii=False)).replace(
            "{{input_current_stack_json}}", self.agenda.get_view()).replace(
            "{{input_conversation_history}}", text_history).replace(
            "{{input_agent_message}}", last_agent_msg_content
        )
        user_msg = UserMessage(role="user", content=user_prompt_str)
        
        assistant_message = generate(
            model=self.user_llm,
            messages=[user_msg],
            tools=None, # State Tracker 不需要工具
            role="user",
            **self.user_llm_args,
        )
        
        raw_output = assistant_message.content or ""
        cost = getattr(assistant_message, "cost", 0.0)

        try:
            raw_output = raw_output.strip()
            think_match = re.search(r'<think>(.*?)</think>', raw_output, re.DOTALL | re.IGNORECASE)
            reasoning = think_match.group(1).strip() if think_match else ""
            action_match = re.search(r'<action>(.*?)</action>', raw_output, re.DOTALL | re.IGNORECASE)
            
            operations = []
            if action_match:
                action_str = action_match.group(1).strip()
                
                # 防御性处理：如果模型在 <action> 里面还套了 ```json ```，需要再次清洗
                if "```" in action_str:
                    if "```json" in action_str:
                        action_str = action_str.split("```json")[1].split("```")[0].strip()
                    else:
                        action_str = action_str.split("```")[1].split("```")[0].strip()
                
                # 解析 JSON List
                # 注意：理想输出直接是 list: [{"op": "WAIT"}]，而不是 {"operations": [...]}
                if action_str:
                    operations = json.loads(action_str)
            else:
                logger.warning("[StateTracker] No <action> tag found in output.")

            log_str = self.agenda.execute_operation(operations)
            stack_operations = {
                "reasoning": reasoning,
                "operations": operations,
                "execution_log": log_str
            }
            # print(f"[StateTracker] Reasoning: {reasoning}")
            # print(f"[StateTracker] Operations: {json.dumps(operations)}")
            # print(f"[StateTracker] Execution Log: {log_str}")

            # state.user_state_dict["agenda_stack"] = {}
            # state.user_state_dict["agenda_stack"]["stack_data"] = self.agenda.stack
            # state.user_state_dict["last_operations"] = operations 
            # state.user_state_dict["last_reasoning"] = reasoning   
        except json.JSONDecodeError as e:
            logger.error(f"[StateTracker] JSON Parse Error: {e}")
            logger.error(f"Action String Content: {action_str if 'action_str' in locals() else 'Not Found'}")
            stack_operations = {}
        except Exception as e:
            logger.error(f"[StateTracker] Failed to parse/execute: {e}")
            logger.error(f"Raw Output: {raw_output}")
            stack_operations = {}

        return cost, stack_operations

    # --------- Step 2: NLG (LLM) ---------

    def _generate_user_utterance(
        self,
        state: UserState,
        last_agent_message: Any,
    ) -> UserMessage:
        """
        根据更新后的 Stack 生成回复。
        """
        # A. 准备数据        
        last_agent_msg_content = getattr(last_agent_message, "content", "")
        text_history = "\n".join(reformulate_messages(state.messages[:-1]))
        if not text_history.strip():
            text_history = "No prior conversation."
            
        # B. 检查 Stack 是否空 (或只剩 Bye)
        # 如果你想由 LLM 决定何时发 ###STOP###，可以在 Prompt 里引导。
        # 或者在这里做硬逻辑：
        # if agenda.is_empty(): ... 
        
        # C. 构造 Prompt
        user_prompt_str = USER_NLG_PROMPT.replace(
            "{{input_user_goal_json}}", json.dumps(self.user_goal_state, indent=2, ensure_ascii=False)).replace(
            "{{input_conversation_history}}", text_history).replace(
            "{{input_agent_message}}", last_agent_msg_content.replace(
            "{{input_updated_stack_json}}", self.agenda.get_view())
        )
        user_msg = UserMessage(role="user", content=user_prompt_str)

        # D. 调用 NLG LLM
        assistant_message = generate(
            model=self.user_llm,
            messages=[user_msg],
            tools=self.tools,
            role="user",
            **self.user_llm_args,
        )
        raw_output = assistant_message.content or ""
        
        try:
            raw_output = raw_output.strip()
            think_match = re.search(r'<think>(.*?)</think>', raw_output, re.DOTALL | re.IGNORECASE)
            reasoning = think_match.group(1).strip() if think_match else ""
            response_match = re.search(r'<response>(.*?)</response>', raw_output, re.DOTALL | re.IGNORECASE)
            user_response = response_match.group(1).strip() if response_match else raw_output
            # print(f"[NLG] Reasoning: {reasoning}")
            # print(f"[NLG] User Response: {user_response}")
            response_generation = {
                "reasoning": reasoning,
                "response": user_response
            }
        except Exception as e:
            logger.error(f"[NLG] Failed to parse response: {e}")
            user_response = raw_output
            response_generation = {}

        return UserMessage(
            role="user",
            content=user_response,
            cost=getattr(assistant_message, "cost", 0.0),
            usage=getattr(assistant_message, "usage", None),
            raw_data=getattr(assistant_message, "raw_data", None),
        ), response_generation

    def generate_next_message(
        self, message: Any, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        
        # 1. 记录 Agent 消息
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)

        # 2. State Tracking (Thinking & Updating Stack)
        cost1, stack_operations = self._update_user_state_dict(state, message)
        # 3. NLG (Speaking based on Stack)
        user_message, response_generation = self._generate_user_utterance(state, message)
        
        user_message.cost += cost1
        user_message.stack_operations = stack_operations
        user_message.response_generation = response_generation
        
        state.messages.append(user_message)
        
        # print("================================ TURN END ================================")
        
        return user_message, state