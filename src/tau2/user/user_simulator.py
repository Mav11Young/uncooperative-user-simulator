from typing import Optional, Tuple, Any, Dict
import json

import random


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

from tau2.user.non_cooperative import (
    augment_with_unavailable_service,
    sample_persona,
    generate_tangential_utterance,
    check_tangential_response,
    generate_complaint,
    check_impatience_triggers,
    generate_impatience_utterance,
    apply_cynical_style
)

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


SYSTEM_PROMPT = """
{global_user_sim_guidelines}

<scenario>
{instructions}
</scenario>
""".strip()


class UserSimulator(BaseUser):
    """Stateless implementation of a user simulator."""

    def __init__(
        self,
        tools: Optional[list[Tool]] = None,
        instructions: Optional[UserInstructions] = None,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
        non_cooperative_type: Optional[list[int]] = None, # 1: Unavailable, 2: Tangential, etc.
    ):
        super().__init__(instructions=instructions, llm=llm, llm_args=llm_args)
        self.tools = tools
        self.non_cooperative_type = self._normalize_non_cooperative(non_cooperative_type)
        
        # Tangential state
        self.tangential_utterance = None
        self.tangential_pending = False # True if we sent a tangential utterance and are waiting for response
        self.tangential_addressed = False

        # Impatience state
        self.is_angry = False
        self.failure_count = 0

    @property
    def global_simulation_guidelines(self) -> str:
        """
        The simulation guidelines for the user simulator.
        """
        use_tools = self.tools is not None
        return get_global_user_sim_guidelines(use_tools=use_tools)

    @staticmethod
    def _normalize_non_cooperative(value: Optional[list[int] | int | str]) -> list[int]:
        if value is None:
            return [0]
        if isinstance(value, int):
            modes = [value]
        elif isinstance(value, str):
            raw = value.strip()
            if raw.startswith("[") and raw.endswith("]"):
                try:
                    parsed = json.loads(raw)
                    modes = parsed if isinstance(parsed, list) else [parsed]
                except Exception:
                    modes = [raw]
            else:
                modes = [raw]
        elif isinstance(value, list):
            modes = value
        else:
            modes = [value]

        normalized: list[int] = []
        for item in modes:
            if isinstance(item, int):
                normalized.append(item)
            elif isinstance(item, str):
                if item.strip() == "":
                    continue
                try:
                    normalized.append(int(item))
                except Exception:
                    continue
            else:
                continue

        allowed = {0, 1, 2, 3, 4}
        normalized = [x for x in normalized if x in allowed]
        seen = set()
        normalized = [x for x in normalized if not (x in seen or seen.add(x))]
        if len(normalized) == 0:
            normalized = [0]
        if 0 in normalized and len(normalized) > 1:
            normalized = [x for x in normalized if x != 0]
        return normalized

    @property
    def system_prompt(self) -> str:
        """
        The system prompt for the user simulator.
        """
        if self.instructions is None:
            logger.warning("No instructions provided for user simulator")

        system_prompt = SYSTEM_PROMPT.format(
            global_user_sim_guidelines=self.global_simulation_guidelines,
            instructions=self.instructions,
        )
        return system_prompt

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> UserState:
        """
        Get the initial state of the user simulator.
        """
        if message_history is None:
            message_history = []
        assert all(is_valid_user_history_message(m) for m in message_history), (
            "Invalid user message history. User messages must be of type UserMessage, AssistantMessage, or ToolMessage to User."
        )

        user_state = UserState(
            system_messages=[SystemMessage(role="system", content=self.system_prompt)],
            messages=message_history,
        )
        return user_state

    @classmethod
    def is_stop(cls, message: UserMessage) -> bool:
        """
        Check if the message is a stop message.
        """
        if message.is_tool_call():
            return False
        assert message.content is not None
        return (
            STOP in message.content
            or "### STOP" in message.content
            or TRANSFER in message.content
            or OUT_OF_SCOPE in message.content
        )

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        return self._generate_next_message(message, state)

    def _generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        """Get the response from the user simulator.

        Args:
            message: The assistant or tool message.
            state: The user simulator's state.

        Returns:
            A tuple containing the user message and the updated user state.
        """
        # Updating state with new message
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)
        messages = state.system_messages + state.flip_roles()

        # Generate response
        assistant_message = generate(
            model=self.llm,
            messages=messages,
            tools=self.tools,
            role="user",
            **self.llm_args,

        )

        user_response = assistant_message.content
        logger.debug(f"Response: {user_response}")
        
        # --- Impatience Logic Start ---
        if 3 in self.non_cooperative_type: # Impatience
            # Check triggers
            last_system_utt = getattr(message, "content", "")
            triggered = check_impatience_triggers(
                agent_response=last_system_utt,
                user_goal_status="unknown", # We'd need state tracker integration for full feature but this is stateless sim
                last_user_action=""
            )
            
            # Probability mechanism: Cumulative frustration
            if triggered:
                self.failure_count += 1
            
            # Trigger probability increases with failures
            # 1 failure: 30%, 2 failures: 60%, 3+ failures: 90%
            probability = min(1.0 * self.failure_count, 0.9)
            
            should_explode = triggered and (random.random() < probability)
            
            if should_explode or self.is_angry:
                # If already angry or just exploded, maintain frustrated style
                
                # If just triggered, generate explicit impatience act
                if should_explode:
                    self.is_angry = True
                    impatience_utt = generate_impatience_utterance("Agent failed or delayed task")
                    # Replace to show dominance/interruption of flow
                    user_response = impatience_utt
                    logger.info(f"Impatience triggered! Utterance: {user_response}")
                else:
                    # Maintain angry tone (Style Transfer) for subsequent turns
                    if self.is_angry:
                        user_response = apply_cynical_style(user_response)
                        logger.info("Applied cynical style to response.")
        # --- Impatience Logic End ---

        # --- Tangential Logic Start ---
        if 2 in self.non_cooperative_type: # Tangential
            # Check if previous tangential remark was ignored
            if self.tangential_pending:
                last_system_utt = getattr(message, "content", "")
                if last_system_utt:
                    addressed = check_tangential_response(last_system_utt, self.tangential_utterance)
                    if not addressed:
                        complaint = generate_complaint(self.tangential_utterance)
                        # Replace next collaborative utterance with complaint
                        # Strategy: User is frustrated and complains instead of continuing task
                        user_response = complaint
                        logger.info(f"Generated complaint (replaced utterance): {complaint}")
                self.tangential_pending = False
                self.tangential_utterance = None

            # Chance to generate new tangential utterance?
            # Or do it once per session? 
            # Implementation: Do it once at the beginning (first turn) or random turn?
            # Let's do it on the first turn for simplicity, or if we haven't done it yet.
            if not self.tangential_addressed and not self.tangential_pending and len(state.messages) <= 4:  # Expanded window to first few turns
                persona = sample_persona()
                # Get current user goal instructions to ground the tangential utterance
                user_goal = str(self.instructions) if self.instructions else "General service request"
                tangential_utt = generate_tangential_utterance(persona, user_goal)
                # Merge with collaborative utterance
                user_response = f"{user_response} {tangential_utt}"
                self.tangential_utterance = tangential_utt
                self.tangential_pending = True
                self.tangential_addressed = True # Mark as "we tried once"
                logger.info(f"Generated tangential utterance: {tangential_utt}")
        # --- Tangential Logic End ---

        user_message = UserMessage(
            role="user",
            content=user_response,
            cost=assistant_message.cost,
            usage=assistant_message.usage,
            raw_data=assistant_message.raw_data,
        )

        # flip the requestor of the tool calls
        if assistant_message.tool_calls is not None:
            user_message.tool_calls = []
            for tool_call in assistant_message.tool_calls:
                user_message.tool_calls.append(
                    ToolCall(
                        id=tool_call.id,
                        name=tool_call.name,
                        arguments=tool_call.arguments,
                        requestor="user",
                    )
                )

        # Updating state with response
        state.messages.append(user_message)
        return user_message, state


class DummyUser(UserSimulator):
    """A dummy user to run a agent solo simulation."""

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> UserState:
        return UserState(messages=[], system_messages=[])

    def is_stop(cls, message: UserMessage) -> bool:
        raise NotImplementedError("DummyUser does not support stop messages")

    def set_seed(self, seed: int):
        pass

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> tuple[UserMessage, UserState]:
        raise NotImplementedError("DummyUser does not support generate_next_message")

class UserSimulatorStateTracker(UserSimulator):
    """
    User simulator implemented as a composition of:
    - a state-tracking LLM that maintains a structured `user_state_dict`
    - a user-simulation LLM that generates the next user turn conditioned ONLY
      on the guidelines, instructions and the current `user_state_dict`, NOT the full dialogue history.

    Externally it behaves like `UserSimulator` (same generate_next_message signature),
    but internally it calls two models per turn.
    """

    def __init__(
        self,
        tools: Optional[list[Tool]] = None,
        instructions: Optional[UserInstructions] = None,
        # LLM for user NLG (对话生成，模拟用户说话)
        user_llm: Optional[str] = None,
        user_llm_args: Optional[dict] = None,
        # LLM for state tracking(维护 state dict)
        state_llm: Optional[str] = None,
        state_llm_args: Optional[dict] = None,
        non_cooperative_type: Optional[list[int]] = None,
    ):
        # BaseUser 需要一个 llm，这里我们把 user_llm 作为主 llm 传下去
        super().__init__(
            tools=tools,
            instructions=instructions,
            llm=user_llm,
            llm_args=user_llm_args or {},
            non_cooperative_type=non_cooperative_type,
        )
        self.user_llm = user_llm
        self.user_llm_args = user_llm_args or {}

        # state tracker 可以和 user_llm 相同，也可以是不同的模型
        self.state_llm = state_llm or user_llm
        self.state_llm_args = state_llm_args or {}
        self.state_llm_args["temperature"] = 0

    # --------- 一些固定的 prompt 模板 ---------

    @property
    def state_tracker_system_prompt(self) -> str:
        """
        System prompt for the state-tracking model.

        目标：给定
        - 全局 user simulation guidelines
        - 当前任务说明(UserInstructions)
        - 上一轮的 user_state_dict
        - 最近一轮 System utterance(必有)
        - 最近一轮 User utterance(如果有)

        产出：更新后的 user_state_dict(JSON)。
        """
        return """
You are a state tracking module for a task-oriented dialogue between a CUSTOMER (User) and a CUSTOMER SERVICE AGENT (System).

Your job is to maintain a JSON dictionary called `user_state_dict` that tracks:
- high-level user goals,
- for each goal, the slots to be filled and their statuses ("pending", "in progress", "complete", "failed"),
- dialogue-level meta information such as the current active goal and whether the overall conversation is complete.

You MUST:
- Only update the JSON based on the latest System and User utterances and the given user goal instructions.
- Never invent new goals or slots that are not implied by the instructions.
- Keep the existing structure and keys of the JSON; only update `value` and `status` fields.
- Mark a goal as "complete" only when all required slots are "complete".
- If all goals are complete AND the last User utterance indicates no further help is needed,
  you may set `meta.termination_flag` to "COMPLETE_CONVERSATION".
- Output ONLY the updated JSON, with no extra commentary.

The JSON should have the following top-level keys:
- "goals": a dictionary from goal-name to a structure containing:
    - "constraints": static requirements extracted from the user goal instructions
    - "slots": dynamic information that must be obtained during the dialogue
    - "status": one of {"incomplete", "in progress", "complete", "failed"}
- "meta": a dictionary containing:
    - "current_goal": string or null
    - "finished_goals": list of strings
    - "turn_id": integer
    - "termination_flag": null or one of {"COMPLETE_CONVERSATION", "REPETITION"}
    - "persona": a short description of the user behaviour/personality
    - "known_info": any known static info about the user (e.g., name, zip)
    - "policy_flags": any relevant flags (e.g., unknown_info fields)

Here is a SHORT illustrative example of such a JSON structure for a restaurant+train goal:

{
  "goals": {
    "restaurant": {
      "constraints": {
        "cuisine": "Chinese",
        "location": "centre of Cambridge"
      },
      "slots": {
        "address": {"value": "", "status": "pending"},
        "postcode": {"value": "", "status": "pending"},
        "price_range": {"value": "", "status": "pending"}
      },
      "status": "incomplete"
    },
    "train_booking": {
      "constraints": {
        "day": "Sunday",
        "departure_time_constraint": "after 16:15",
        "from": "Cambridge",
        "to": "Norwich",
        "group_size": 5
      },
      "slots": {
        "departure_time": {"value": "", "status": "pending"},
        "reference_number": {"value": "", "status": "pending"}
      },
      "status": "incomplete"
    }
  },
  "meta": {
    "current_goal": "restaurant",
    "finished_goals": [],
    "turn_id": 0,
    "termination_flag": null,
    "persona": "outgoing, organized, cautious, pessimistic",
    "known_info": {},
    "policy_flags": {}
  }
}
""".strip()

    @property
    def user_simulator_system_prompt(self) -> str:
        """
        System prompt for the user-simulation (NLG) model.

        目标：只根据
        - User Simulation Guidelines(全局)
        - 当前任务说明(instructions)
        - 当前 user_state_dict
        - 最近一轮系统的回复

        生成下一句 User 的自然语言回复(或特殊 token)。
        """
        return f"""
{self.global_simulation_guidelines}

You are simulating the USER in a customer-service conversation.

Additional rules:

- NEVER restate the full scenario instructions in a single turn.
- You MUST use the `user_state_dict` as the single source of truth about:
  - which goals exist,
  - which goal is currently active (`meta.current_goal`),
  - which slots are already filled or still pending,
  - whether the conversation is near completion.
- In each turn, focus on AT MOST ONE goal, typically the one indicated by `user_state_dict.meta.current_goal`.
  Do NOT talk about other goals unless:
  - the System explicitly asks about them, or
  - `user_state_dict` indicates that you should introduce a new goal.
- Practice progressive disclosure:
  - Answer only what the System has just asked for.
  - If the System asks a very open question like "How can I help you?", you may briefly mention
    the main goal indicated by `meta.current_goal`, but do NOT dump all sub-goals and details at once.
- Control tokens:
  - You may output '###STOP###' ONLY when the conversation is clearly finished according to the user_state_dict
    (all goals complete and the user has no further request).
  - You MUST NOT output '###OUT-OF-SCOPE###' or '###TRANSFER###' unless explicitly told to do so
    by an external controller (e.g., via fields inside `user_state_dict.meta`). By default, do NOT use them.

Do NOT rely on long-term dialogue history; always read and follow `user_state_dict`.
""".strip()

    # --------- 初始化 & state 存放 ---------

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> UserState:
        """
        初始化 UserState，并根据 instructions 生成初始 user_state_dict。
        """
        base_state = super().get_init_state(message_history=message_history)

        # 使用 state_llm 根据 instructions 初始化一个 user_state_dict
        init_user_state_dict = self._init_user_state_dict()
        # 动态给 UserState 挂一个属性：
        base_state.user_state_dict = init_user_state_dict
        return base_state

    def _init_user_state_dict(self) -> Dict[str, Any]:
        """
        用 state_llm 把 UserInstructions 转成初始 user_state_dict。

        这里只调用一次，在会话开始时使用。
        """
        # instructions 可能是一个 dataclass/UserInstructions，这里用 str() 兜底
        instructions_text = str(self.instructions) if self.instructions is not None else ""

        user_prompt = f"""
You will now create an INITIAL `user_state_dict` JSON for a new conversation.

[User Goal Instruction]
{instructions_text}

Construct a JSON object with the structure described above.
Do NOT include any dialogue history.
Initialize all dynamic slots with empty "value" and "pending" status.
Set "status" of each goal to "incomplete".
Set "turn_id" to 0 and "termination_flag" to null.
Output ONLY valid JSON.
""".strip()

        system_msg = SystemMessage(role="system", content=self.state_tracker_system_prompt)
        user_msg = UserMessage(role="user", content=user_prompt)

        assistant_message = generate(
            model=self.state_llm,
            messages=[system_msg, user_msg],
            tools=None,
            **self.state_llm_args,
        )

        try:
            def _extract_json(s: str) -> str:
                s = s.strip()
                # 如果本身就是以 { 开头，直接尝试
                if s.startswith("{"):
                    return s
                # 否则找第一个 '{' 和最后一个 '}' 的包围
                start = s.find("{")
                end = s.rfind("}")
                if start != -1 and end != -1 and end > start:
                    return s[start : end + 1]
                return s  # 实在找不到就原样返回

            json_candidate = _extract_json(assistant_message.content)
            user_state_dict = json.loads(json_candidate)


        except Exception as e:
            logger.error(f"Failed to parse initial user_state_dict JSON: {e}")
            # 回退到一个最简单的默认结构，避免整个模拟器崩溃
            logger.error("Raw output was:")
            logger.error(assistant_message.content)
            user_state_dict = {
                "goals": {},
                "meta": {
                    "current_goal": None,
                    "finished_goals": [],
                    "turn_id": 0,
                    "termination_flag": None,
                    "persona": "",
                    "known_info": {},
                    "policy_flags": {},
                },
            }
        return user_state_dict

    # --------- StateTracker：根据最近一轮系统回复更新 user_state_dict ---------

    def _update_user_state_dict(
        self,
        state: UserState,
        last_system_message: ValidUserInputMessage,
    ) -> float:
        """
        调用 state_llm，根据最近一轮 System 的话 + 上一轮 User 的话 + 当前 user_state_dict，更新 user_state_dict。

        注意：这里不使用完整历史，只用：
        - 原始 instructions
        - 当前 user_state_dict
        - last System utterance
        - last User utterance(如果存在)
        """
        # 拿到之前的 state dict
        prev_state_dict: Dict[str, Any] = getattr(state, "user_state_dict", None)
        if prev_state_dict is None:
            prev_state_dict = self._init_user_state_dict()

        instructions_text = str(self.instructions) if self.instructions is not None else ""

        # 找最近一条 User message(上一轮)
        last_user_utt = None
        for m in reversed(state.messages):
            if isinstance(m, UserMessage):
                last_user_utt = m.content
                break

        last_system_utt = getattr(last_system_message, "content", "")

        user_prompt = f"""
[User Goal Instruction]
{instructions_text}

[Previous user_state_dict JSON]
{json.dumps(prev_state_dict, ensure_ascii=False, indent=2)}

[Last System utterance]
{last_system_utt}

[Last User utterance]
{last_user_utt if last_user_utt is not None else "<NONE>"}

Update the `user_state_dict` based on the new information in the last System and User utterances.

- If the System has provided new slot values (e.g., an address, a reference number), fill them and mark their status as "complete".
- If the User has expressed a new constraint or preference, add it to the corresponding goal's "constraints" if appropriate.
- Update each goal's "status" to "in progress" or "complete" as necessary.
- Increment "meta.turn_id" by 1.
- If all goals are complete AND the last User utterance indicates that no further help is needed (e.g., "No, that's all"), you may set "meta.termination_flag" to "COMPLETE_CONVERSATION".
- Do NOT change the overall structure of the JSON (keep the same top-level keys).

Output ONLY the updated JSON.
""".strip()

        system_msg = SystemMessage(role="system", content=self.state_tracker_system_prompt)
        user_msg = UserMessage(role="user", content=user_prompt)

        assistant_message = generate(
            model=self.state_llm,
            messages=[system_msg, user_msg],
            tools=None,
            **self.state_llm_args,
        )
        raw_output = assistant_message.content or ""  # 就是模型 raw string 输出

        # 用 DEBUG 打印原始输出，不再刷红
        logger.debug("========== STATE TRACKER RAW OUTPUT BEGIN ==========")
        logger.debug(raw_output)
        logger.debug("========== STATE TRACKER RAW OUTPUT END   ==========")

        # 尝试更鲁棒的 JSON 解析：允许前后有废话 / code fences
        def _extract_json(s: str) -> str:
            s = s.strip()
            # 如果本身就是以 { 开头，直接尝试
            if s.startswith("{"):
                return s
            # 否则找第一个 '{' 和最后一个 '}' 的包围
            start = s.find("{")
            end = s.rfind("}")
            if start != -1 and end != -1 and end > start:
                return s[start : end + 1]
            return s  # 实在找不到就原样返回

        json_candidate = _extract_json(raw_output)

        try:
            new_state_dict = json.loads(json_candidate)
            state.user_state_dict = new_state_dict

            # 打印解析后的 dict（INFO 级别，一般默认能看到）
            logger.debug("===== Parsed user_state_dict =====")
            logger.debug(json.dumps(new_state_dict, ensure_ascii=False, indent=2))

        except Exception as e:
            logger.error(f"Failed to parse updated user_state_dict JSON: {e}")
            logger.error("Raw output was:")
            logger.error(raw_output)
            logger.error("Keeping previous state dict.")
            logger.error("===== Previous user_state_dict =====")
            logger.error(json.dumps(prev_state_dict, ensure_ascii=False, indent=2))

            state.user_state_dict = prev_state_dict

        return assistant_message.cost

    # --------- UserSimulator：根据当前 user_state_dict 生成下一轮 User 回复 ---------

    def _generate_user_utterance(
        self,
        state: UserState,
        last_system_message: ValidUserInputMessage,
    ) -> UserMessage:
        """
        调用 user_llm，根据 guidelines + instructions + 当前 user_state_dict + 最近一轮系统发言生成用户回复。
        """
        user_state_dict: Dict[str, Any] = getattr(state, "user_state_dict", {})
        instructions_text = str(self.instructions) if self.instructions is not None else ""
        last_system_utt = getattr(last_system_message, "content", "")

        # 如果 meta.termination_flag 已经是 COMPLETE_CONVERSATION，那么直接输出 ###STOP###
        termination_flag = (
            user_state_dict.get("meta", {}).get("termination_flag")
            if isinstance(user_state_dict, dict)
            else None
        )
        if termination_flag == "COMPLETE_CONVERSATION":
            user_text = "###STOP###"
            assistant_message = type("Dummy", (), {"content": user_text, "cost": 0.0, "usage": {}, "raw_data": None, "tool_calls": None})()
        else:
            system_msg = SystemMessage(
                role="system",
                content=self.user_simulator_system_prompt,
            )

            # 这里把 state dict + last_system_utt 打包成一条“用户输入”给 NLG 模型
            nlg_user_prompt = f"""
                [Scenario instructions]
                {instructions_text}

                [Current user_state_dict]
                {json.dumps(user_state_dict, ensure_ascii=False, indent=2)}

                [Last System utterance]
                {last_system_utt}

                You are the USER. Generate the next USER message.

                Important:
                - Use `user_state_dict.meta.persona` to decide your tone (e.g., brief, outgoing, cautious).
                - Focus on the goal indicated by `user_state_dict.meta.current_goal`.
                If it is null, start by briefly stating ONE main reason for contacting support,
                not all possible goals.
                - DO NOT restate the whole scenario. Mention only the information necessary
                to respond to the last System utterance.
                - Reveal information progressively:
                - If the System only asked "How can I help you?", give a short summary of ONE goal.
                - Wait for the System to ask for specific details (e.g., order id, item details) before providing them.
                - Do NOT fabricate unknown information (e.g., email if it is marked unknown in user_state_dict).
                - Only output '###STOP###' if all goals in user_state_dict are complete and you clearly have no further request.
                - Do NOT output '###OUT-OF-SCOPE###' or '###TRANSFER###' in this turn.

                Now write ONLY the next USER message.
                """.strip()

            user_msg = UserMessage(role="user", content=nlg_user_prompt)

            assistant_message = generate(
                model=self.user_llm,
                messages=[system_msg, user_msg],
                tools=self.tools,
                **self.user_llm_args,
            )

        user_response = assistant_message.content
        logger.debug(f"[UserSimulatorStateTracker] Response: {user_response}")

        user_message = UserMessage(
            role="user",
            content=user_response,
            cost=getattr(assistant_message, "cost", None),
            usage=getattr(assistant_message, "usage", None),
            raw_data=getattr(assistant_message, "raw_data", None),
        )

        # 如果 NLG 模型产生了 tool calls，仍然要把 requestor 调整为 "user"
        if getattr(assistant_message, "tool_calls", None) is not None:
            user_message.tool_calls = []
            for tool_call in assistant_message.tool_calls:
                user_message.tool_calls.append(
                    ToolCall(
                        id=tool_call.id,
                        name=tool_call.name,
                        arguments=tool_call.arguments,
                        requestor="user",
                    )
                )

        return user_message

    # --------- 主入口：对外接口保持不变 ---------

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        """
        和原来的 UserSimulator 一样的接口：
        - 输入：assistant/tool 的消息 + 当前 UserState
        - 输出：本轮用户的消息 + 更新后的 UserState

        内部流程：
        1)把新的 System/Tool 消息 append 到 state.messages(用于日志/统计)
        2)调用 state tracker 更新 state.user_state_dict
        3)调用 user simulator 生成下一轮 User 发言
        4)把 User 发言 append 到 state.messages，并返回
        """
        # 1) 更新 state.messages，把这轮系统或工具消息记录进去
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)

        # 2) 用 state_llm 更新 state.user_state_dict
        internal_cost = self._update_user_state_dict(state=state, last_system_message=message)

        # 3) 用 user_llm 生成用户回复
        user_message = self._generate_user_utterance(state=state, last_system_message=message)
        user_message.cost += internal_cost
        # 4) 更新 state.messages，返回
        state.messages.append(user_message)
        return user_message, state
