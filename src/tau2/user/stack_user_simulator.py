from typing import Optional, Tuple, Any, Dict
import json


from loguru import logger

from tau2.data_model.message import (
    Message,
    MultiToolMessage,
    SystemMessage,
    ToolCall,
    UserMessage,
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
from tau2.user.prompts import USER_NLG_SYSTEM_PROMPT, USER_NLG_USER_PROMPT, STATE_TRACKER_SYSTEM_PROMPT, STATE_TRACKER_USER_PROMPT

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


class UserSimulatorStateTracker(UserSimulator):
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
        user_llm_args: Optional[dict] = None,
        state_llm: Optional[str] = None,
        state_llm_args: Optional[dict] = None,
    ):
        super().__init__(
            tools=tools,
            instructions=instructions,
            llm=user_llm, # Base class uses this, but we override flow
            llm_args=user_llm_args or {},
        )
        self.user_goal_state = user_goal_state
        
        self.user_llm = user_llm
        self.user_llm_args = user_llm_args or {}

        # State tracker usually needs low temp for logic
        self.state_llm = state_llm or user_llm
        self.state_llm_args = state_llm_args or {}
        self.state_llm_args["temperature"] = 0.0

    # --------- Initialization ---------

    def get_init_state(self, message_history: Optional[list] = None) -> UserState:
        """Initialize UserState with the AgendaStack."""
        base_state = super().get_init_state(message_history=message_history)

        # 1. 初始化 user_state_dict
        # 我们把 AgendaStack 序列化后存入 dict，方便持久化
        # 实际运行时，我们会把它反序列化为 Python 对象
        agenda = AgendaStack(self.user_goal_state.get("primary_objectives", []))
        
        base_state.user_state_dict = {
            "stack_data": agenda.stack, # 保存 list 数据
            "history_completed": []
        }
        
        return base_state

    # --------- Step 1: State Tracker (LLM + Logic) ---------

    def _update_user_state_dict(
        self,
        state: UserState,
        last_system_message: Any,
    ) -> float:
        """
        1. 重建 AgendaStack 对象。
        2. 调用 LLM 获取 Operations。
        3. 执行 Operations 更新 Stack。
        4. 保存回 state.user_state_dict。
        """
        # A. 恢复 Python 对象
        current_stack_data = state.user_state_dict.get("stack_data", [])
        agenda = AgendaStack() 
        agenda.stack = current_stack_data # HACK: 直接注入数据
        
        last_agent_msg_content = getattr(last_system_message, "content", "")

        # B. 构造 Prompt
        system_msg = SystemMessage(role="system", content=STATE_TRACKER_SYSTEM_PROMPT)
        
        user_prompt_str = STATE_TRACKER_USER_PROMPT.format(
            user_goal_json=json.dumps(self.user_goal_state, indent=2, ensure_ascii=False),
            current_stack_json=agenda.get_view(),
            agent_message=last_agent_msg_content
        )
        user_msg = UserMessage(role="user", content=user_prompt_str)

        # C. 调用 State LLM
        assistant_message = generate(
            model=self.state_llm,
            messages=[system_msg, user_msg],
            tools=None, # State Tracker 不需要工具
            **self.state_llm_args,
        )
        
        # D. 解析 Output
        raw_output = assistant_message.content or ""
        cost = getattr(assistant_message, "cost", 0.0)
        
        try:
            # 简单的 JSON 提取逻辑
            json_str = raw_output.strip()
            if "```json" in json_str:
                json_str = json_str.split("```json")[1].split("```")[0].strip()
            elif "```" in json_str:
                json_str = json_str.split("```")[1].split("```")[0].strip()
            
            parsed_output = json.loads(json_str)
            operations = parsed_output.get("operations", [])
            reasoning = parsed_output.get("reasoning", "")
            
            logger.info(f"[StateTracker] Reasoning: {reasoning}")
            logger.info(f"[StateTracker] Operations: {json.dumps(operations)}")

            # E. 执行更新 (核心逻辑)
            # AgendaStack 的 execute_operation 方法支持 list 输入
            log_str = agenda.execute_operation(operations)
            logger.info(f"[StateTracker] Execution Log: {log_str}")

            # F. 保存回 State
            state.user_state_dict["stack_data"] = agenda.stack
            state.user_state_dict["last_operations"] = operations # Debug用
            state.user_state_dict["last_reasoning"] = reasoning   # Debug用

        except Exception as e:
            logger.error(f"[StateTracker] Failed to parse/execute: {e}")
            logger.error(f"Raw Output: {raw_output}")
            # 出错时保持 Stack 不变，防止崩溃

        return cost

    # --------- Step 2: NLG (LLM) ---------

    def _generate_user_utterance(
        self,
        state: UserState,
        last_system_message: Any,
    ) -> UserMessage:
        """
        根据更新后的 Stack 生成回复。
        """
        # A. 准备数据
        current_stack_data = state.user_state_dict.get("stack_data", [])
        agenda = AgendaStack()
        agenda.stack = current_stack_data
        
        last_agent_msg_content = getattr(last_system_message, "content", "")

        # B. 检查 Stack 是否空 (或只剩 Bye)
        # 如果你想由 LLM 决定何时发 ###STOP###，可以在 Prompt 里引导。
        # 或者在这里做硬逻辑：
        # if agenda.is_empty(): ... 
        
        # C. 构造 Prompt
        system_msg = SystemMessage(role="system", content=USER_NLG_SYSTEM_PROMPT)
        
        user_prompt_str = USER_NLG_USER_PROMPT.format(
            user_goal_json=json.dumps(self.user_goal_state, indent=2, ensure_ascii=False),
            current_stack_json=agenda.get_view(), # 这是更新后的 Stack
            agent_message=last_agent_msg_content
        )
        user_msg = UserMessage(role="user", content=user_prompt_str)

        # D. 调用 NLG LLM
        assistant_message = generate(
            model=self.user_llm,
            messages=[system_msg, user_msg],
            tools=self.tools,
            **self.user_llm_args,
        )

        user_response = assistant_message.content
        logger.info(f"[UserSimulator] Response: {user_response}")

        # 构造 UserMessage 对象返回
        return UserMessage(
            role="user",
            content=user_response,
            cost=getattr(assistant_message, "cost", 0.0),
            usage=getattr(assistant_message, "usage", None),
            raw_data=getattr(assistant_message, "raw_data", None),
        )

    # --------- Main Entry ---------

    def generate_next_message(
        self, message: Any, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        
        # 1. 记录 Agent 消息
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)

        # 2. State Tracking (Thinking & Updating Stack)
        cost1 = self._update_user_state_dict(state, message)

        # 3. NLG (Speaking based on Stack)
        user_message = self._generate_user_utterance(state, message)
        user_message.cost += cost1

        # 4. 记录 User 消息
        state.messages.append(user_message)
        
        return user_message, state