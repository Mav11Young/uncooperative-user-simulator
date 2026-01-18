from typing import Optional, Tuple, Any, Dict, List, Union
import json
import re
from loguru import logger
import copy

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
from src.tau2.user.prompt_stack_user_simulator_v2.agenda_stack import AgendaStack, AgendaStackError
from src.tau2.user.prompt_stack_user_simulator_v2.prompts import STACK_UPDATE_PROMPT, USER_NLG_PROMPT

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
        # 如果找不到目标标签，不要直接返回 raw_output，因为那里面包含 <reason>
        # 我们应该把 <reason>...</reason> 替换为空，剩下的通常就是回复内容
        logger.warning(f"[{target_tag.upper()}] Tag missing, utilizing cleanup fallback.")
        
        # 移除完整的 <reason>...</reason>
        cleaned_text = re.sub(r'<reason>.*?</reason>', '', raw_output, flags=re.DOTALL | re.IGNORECASE)
        # 移除可能没闭合的 <reason>...
        cleaned_text = re.sub(r'<reason>.*', '', cleaned_text, flags=re.DOTALL | re.IGNORECASE)
        cleaned_text = cleaned_text.replace(f"<{target_tag}>", "").replace(f"</{target_tag}>", "")
        content = cleaned_text.strip()

    return reasoning, content

def extract_json_from_markdown(text: str) -> List[Any]:
    """
    从文本中防御性地提取 JSON
    """
    text = text.strip()
    # 尝试提取 markdown 代码块
    if "```" in text:
        # 优先找 json 块
        pattern = r"```json(.*?)```"
        match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
        if match:
            text = match.group(1)
        else:
            # 其次找普通代码块
            pattern = r"```(.*?)```"
            match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
            if match:
                text = match.group(1)
    
    # 尝试加载
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        logger.warning(f"Failed to parse JSON directly: {text[:50]}...")
        return []


class PromptStackUserSimulatorV2(UserSimulator):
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

    def _update_user_state_dict(
        self,
        state: UserState,
        last_agent_message: Any,
        max_retries: int = 3
    ) -> float:
        """
        带 Retry 机制的状态更新。
        """        
        last_agent_msg_content = getattr(last_agent_message, "content", "")
        text_history = "\n".join(reformulate_messages(state.messages[:-1]))
        if not text_history.strip():
            text_history = "No prior conversation."

        # 准备 Prompt 模板 (不变)
        base_prompt_template = STACK_UPDATE_PROMPT.replace(
            "{{input_user_goal_json}}", json.dumps(self.user_goal_state, indent=2, ensure_ascii=False)).replace(
            "{{input_conversation_history}}", text_history).replace(
            "{{input_agent_message}}", last_agent_msg_content
        )
        
        total_cost = 0.0
        final_stack_operations = {}
        
        # === Retry Loop ===
        for attempt in range(max_retries):
            # 1. 动态填充当前的 Stack View (每次 Retry 可能不需要变，但在某些变种逻辑中可能需要)
            # 这里我们始终基于 self.agenda (也就是上一步成功的状态) 生成 Prompt
            user_prompt_str = base_prompt_template.replace(
                "{{input_current_stack_json}}", self.agenda.get_view()
            )
            
            # 如果是重试，可以考虑追加一个 System Prompt 提示模型上次错了（可选优化）
            if attempt > 0:
                 user_prompt_str += f"\n\nNote: Previous attempt failed. Please ensure strictly valid JSON format and valid stack operations."

            user_msg = UserMessage(role="user", content=user_prompt_str)
            
            # 2. 调用 LLM
            assistant_message = generate(
                model=self.user_llm,
                messages=[user_msg],
                tools=None,
                role="user",
                **self.user_llm_args,
            )
            
            raw_output = assistant_message.content or ""
            total_cost += getattr(assistant_message, "cost", 0.0)

            try:
                # 3. 解析 (使用上一轮提供的辅助函数)
                reasoning, action_str = parse_llm_output(raw_output, "action")
                
                if action_str:
                    operations = extract_json_from_markdown(action_str)
                else:
                    # 如果为空，视作空操作列表
                    operations = []
                
                # 4. === 事务性执行 ===
                # 创建 Agenda 的深拷贝副本进行测试
                temp_agenda = copy.deepcopy(self.agenda)
                
                # 尝试在副本上执行。如果 operations 有逻辑错误 (如 POP 空栈)，这里会抛出 AgendaStackError
                # 如果 operations 格式非 JSON，extract_json 可能返回 [] 或抛错，视具体实现而定
                log_str = temp_agenda.execute_operation(operations)
                
                # 5. === 提交 ===
                # 如果代码走到这里，说明没有抛出异常，操作合法
                self.agenda = temp_agenda # 更新真正的 agenda
                
                final_stack_operations = {
                    "reasoning": reasoning,
                    "operations": operations,
                    "execution_log": log_str,
                    "raw_output": raw_output,
                    "attempts": attempt + 1
                }
                
                # 成功，跳出循环
                break 

            except (AgendaStackError, json.JSONDecodeError, Exception) as e:
                logger.warning(f"[StateTracker] Attempt {attempt + 1}/{max_retries} failed: {e}")
                # 可以在这里打印错误的 operations 以便调试
                # 失败了，temp_agenda 被丢弃，self.agenda 保持原样，进入下一次循环
                
                if attempt == max_retries - 1:
                    # 最后一次也失败了
                    logger.error(f"[StateTracker] All retries failed. Keeping stack unchanged.")
                    final_stack_operations = {
                        "reasoning": reasoning if 'reasoning' in locals() else "",
                        "operations": [], # 记录为空
                        "execution_log": f"Failed after {max_retries} retries. Error: {str(e)}",
                        "raw_output": raw_output,
                        "error": str(e)
                    }

        return total_cost, final_stack_operations
    # --------- Step 2: NLG (LLM) ---------

    def _generate_user_utterance(
        self,
        state: UserState,
        last_agent_message: Any,
    ) -> UserMessage:
        last_agent_msg_content = getattr(last_agent_message, "content", "")
        text_history = "\n".join(reformulate_messages(state.messages[:-1]))
        if not text_history.strip():
            text_history = "No prior conversation."
            
        user_prompt_str = USER_NLG_PROMPT.replace(
            "{{input_user_goal_json}}", json.dumps(self.user_goal_state, indent=2, ensure_ascii=False)).replace(
            "{{input_conversation_history}}", text_history).replace(
            "{{input_agent_message}}", last_agent_msg_content).replace(
            "{{input_updated_stack_json}}", self.agenda.get_view()
        )
        
        user_msg = UserMessage(role="user", content=user_prompt_str)

        assistant_message = generate(
            model=self.user_llm,
            messages=[user_msg],
            tools=self.tools,
            role="user",
            **self.user_llm_args,
        )
        raw_output = assistant_message.content or ""
        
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
        return user_message, state