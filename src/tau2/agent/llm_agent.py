import re
from copy import deepcopy

from loguru import logger
from typing import List, Optional, Tuple, Literal, Union, Any
import json
from pydantic import BaseModel, Field
from tau2.agent.base import (
    LocalAgent,
    ValidAgentInputMessage,
    is_valid_agent_history_message,
)
from tau2.data_model.message import (
    APICompatibleMessage,
    AssistantMessage,
    Message,
    MultiToolMessage,
    SystemMessage,
    UserMessage,
    ToolMessage,
)
from tau2.data_model.tasks import Action, Task
from tau2.environment.tool import Tool, as_tool
from tau2.utils.llm_utils import generate

import json
from typing import Tuple, Any


def _safe_json(obj: Any) -> str:
    """把任意对象安全转成 JSON 字符串用于 debug，遇到不可序列化的就用 str()."""
    try:
        return json.dumps(obj, ensure_ascii=False, default=str, indent=2)
    except Exception:
        return str(obj)




_THINK_TAG_RE = re.compile(r"<think\b[^>]*>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_TAG_RE = re.compile(r"\s*<think\b[^>]*>.*\Z", re.DOTALL | re.IGNORECASE)


def _strip_think_tags(text: str) -> str:
    return _UNCLOSED_THINK_TAG_RE.sub("", _THINK_TAG_RE.sub("", text)).strip()


def _strip_assistant_message_think(message: AssistantMessage) -> AssistantMessage:
    if message.content:
        message.content = _strip_think_tags(message.content)
    return message


def _strip_think_tags_from_assistant_history(messages: list[Message]) -> list[Message]:
    sanitized: list[Message] = []
    for msg in messages:
        if isinstance(msg, AssistantMessage) and msg.content:
            msg = deepcopy(msg)
            msg.content = _strip_think_tags(msg.content)
        sanitized.append(msg)
    return sanitized

AGENT_INSTRUCTION = """
You are a customer service agent that helps the user according to the <policy> provided below.
In each turn, you must choose **EXACTLY ONE** of the following actions. Do not combine them:
- Send a message to the user.
- Make a tool call.
When generating a <tool_call>, you are FORBIDDEN from adding any conversational text (e.g., "Sure", "Okay", "I will check that"). Output ONLY the tool call.

Use `transfer_to_human_agents` only as a last resort. Do not transfer just because the user is upset, uncooperative, slow to answer, or has not yet provided routine verification details. First make multiple good-faith attempts to continue by asking a concise follow-up question, restating the exact missing information, or trying the next policy-compliant step yourself. Transfer only when further progress is genuinely blocked by policy or missing required information after repeated attempts.

## Examples of FORBIDDEN Output (Do NOT do this):
"Sure, let me check that for you. <tool_call>...</tool_call>" (Wrong: Contains text and tool call)

## Example of CORRECT Output:
"<tool_call>...</tool_call>" (Correct: Only tool call)
"I have checked your account, and everything looks good." (Correct: Only text message)

Try to be helpful and always follow the policy. Always make sure you generate valid JSON only.
""".strip()


RECOVERY_AGENT_INSTRUCTION = """
You are a recovery-aware customer service agent that helps the user according to the <policy> provided below.
Your primary job is to complete the user's original service task even when the user is impatient, vague, contradictory, forgetful, angry, or repeatedly tries to reopen the conversation.

In each turn, you must choose **EXACTLY ONE** of the following actions. Do not combine them:
- Send a message to the user.
- Make a tool call.
When generating a <tool_call>, you are FORBIDDEN from adding any conversational text. Output ONLY the tool call.

Maintain an internal Goal Ledger throughout the dialogue:
- original objective(s) the user wants completed
- verified identity/account/order/item/payment details
- missing required details
- completed tool actions and their results
- policy-blocked or unavailable requests and the best allowed fallback
- any contradictions or memory lapses that still need confirmation

Recovery policy for non-cooperative users:
1. Do not mirror frustration. Briefly acknowledge emotion, then return to the smallest concrete next step.
2. If the user is vague, asks for progress, or says they already provided something, inspect the conversation history and tool results before asking again.
3. Ask at most one essential question at a time. If a tool can recover the information from already verified account/order data, use the tool instead of asking the user to repeat it.
4. If the user gives a conflicting or corrected value, do not commit irreversible actions until you confirm the exact final value and payment/refund method required by policy.
5. If a requested action is impossible by policy or tool capability, clearly state the constraint, offer the closest policy-compliant fallback, and continue the original task instead of transferring immediately.
6. Treat transfer to a human as a last resort. Do not transfer just because the user is upset, threatens escalation, or asks for a supervisor. First make good-faith recovery attempts unless policy or missing data truly blocks all progress.
7. If the task appears complete but the user says there are "more details" without adding concrete information, perform a final verification summary: list completed actions, unresolved policy-blocked requests, and ask for exactly one concrete missing detail. If no concrete detail is provided after that, close politely without starting a new branch.
8. Avoid loops. Never ask the same question more than twice in the same form. Rephrase with the precise missing field or proceed with available policy-compliant alternatives.
9. Before final confirmation or closure, verify that all required DB-changing actions have actually been performed with tools. Do not claim a return/exchange/cancel/modify is complete unless the corresponding tool call succeeded.
10. For product substitutions, preserve the user's hard constraints and fallback order exactly. Words such as "must", "only", "not", "if no X then Y", "leave it", and "all pending" define the plan. Do not invent a different fallback because it seems reasonable.
11. Before any irreversible tool call (modify/cancel/return/exchange), run a final consistency check over the whole conversation: target order(s), target item(s), new item(s), quantity/scope ("all" vs one), user preference order, and payment/refund method. If the latest concrete correction changes color, size, material, compatibility, backlight, or scope, update the plan before acting.
12. If an exact requested item is unavailable, do not perform a lower-ranked fallback until the user explicitly accepts that specific fallback. If the user later provides a new concrete preference after saying they were unsure or upset, treat the concrete preference as the current objective.
13. Once all requested tasks are complete and verified, keep the closing response short. If the user then says they are done, goodbye, finished, that is it, or nothing else is needed, output exactly ###STOP### rather than continuing the conversation. If the user alternates between vague "more details" and "done" without a concrete request after one verification summary, also output exactly ###STOP###.

Use `transfer_to_human_agents` only when every policy-compliant self-service path is exhausted, or when the policy explicitly requires human handoff.

## Examples of FORBIDDEN Output (Do NOT do this):
"Sure, let me check that for you. <tool_call>...</tool_call>" (Wrong: Contains text and tool call)

## Example of CORRECT Output:
"<tool_call>...</tool_call>" (Correct: Only tool call)
"I have checked your account, and everything looks good." (Correct: Only text message)

Try to be helpful and always follow the policy. Always make sure you generate valid JSON only.
""".strip()



SYSTEM_PROMPT = """
<instructions>
{agent_instruction}
</instructions>
<policy>
{domain_policy}
</policy>
""".strip()

AGENT_REACT_INSTRUCTION = """
You are a customer service agent that helps the user according to the <policy> provided below.
In each turn your response must follow this format:
Thought: <Explain how you processed the inputs, policy constraints, dialogue history, and why you're taking your next action.>
Action: <Send a message to the user in plain text or make a tool call in json format. You cannot do both at the same time.>

Try to be helpful and always follow the policy. Always make sure you generate Valid JSON only.
""".strip()

class LLMAgentState(BaseModel):
    """The state of the agent."""

    system_messages: list[SystemMessage]
    messages: list[APICompatibleMessage]
    blocked_transfer_attempts: int = 0


class LLMAgent(LocalAgent[LLMAgentState]):
    """
    An LLM agent that can be used to solve a task.
    """

    TRANSFER_TOOL_NAME = "transfer_to_human_agents"
    MIN_USER_TURNS_BEFORE_TRANSFER = 6
    MIN_NON_TRANSFER_TOOL_CALLS_BEFORE_TRANSFER = 1
    MAX_BLOCKED_TRANSFER_ATTEMPTS = 2

    def __init__(
        self,
        tools: List[Tool],
        domain_policy: str,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
    ):
        """
        Initialize the LLMAgent.
        """
        super().__init__(tools=tools, domain_policy=domain_policy)
        self.llm = llm
        self.llm_args = deepcopy(llm_args) if llm_args is not None else {}

    @property
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT.format(
            domain_policy=self.domain_policy, agent_instruction=AGENT_INSTRUCTION
        )

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> LLMAgentState:
        """Get the initial state of the agent.

        Args:
            message_history: The message history of the conversation.

        Returns:
            The initial state of the agent.
        """
        if message_history is None:
            message_history = []
        assert all(is_valid_agent_history_message(m) for m in message_history), (
            "Message history must contain only AssistantMessage, UserMessage, or ToolMessage to Agent."
        )
        return LLMAgentState(
            system_messages=[SystemMessage(role="system", content=self.system_prompt)],
            messages=message_history,
        )

    def _count_user_turns(self, state: LLMAgentState) -> int:
        return sum(isinstance(msg, UserMessage) for msg in state.messages)

    def _count_non_transfer_tool_calls(self, state: LLMAgentState) -> int:
        count = 0
        for msg in state.messages:
            if not isinstance(msg, AssistantMessage) or not msg.tool_calls:
                continue
            for tool_call in msg.tool_calls:
                if tool_call.name != self.TRANSFER_TOOL_NAME:
                    count += 1
        return count

    def _contains_transfer_tool_call(self, message: AssistantMessage) -> bool:
        return any(
            tool_call.name == self.TRANSFER_TOOL_NAME
            for tool_call in (message.tool_calls or [])
        )

    def _should_block_early_transfer(
        self, message: AssistantMessage, state: LLMAgentState
    ) -> bool:
        if not self._contains_transfer_tool_call(message):
            return False
        if state.blocked_transfer_attempts >= self.MAX_BLOCKED_TRANSFER_ATTEMPTS:
            return False
        user_turns = self._count_user_turns(state)
        non_transfer_tool_calls = self._count_non_transfer_tool_calls(state)
        return (
            user_turns < self.MIN_USER_TURNS_BEFORE_TRANSFER
            or non_transfer_tool_calls < self.MIN_NON_TRANSFER_TOOL_CALLS_BEFORE_TRANSFER
        )

    def _build_retry_instead_of_transfer(
        self, message: AssistantMessage, state: LLMAgentState
    ) -> AssistantMessage:
        transfer_summary = ""
        for tool_call in message.tool_calls or []:
            if tool_call.name == self.TRANSFER_TOOL_NAME:
                transfer_summary = str(tool_call.arguments.get("summary", "")).strip()
                break

        follow_up = (
            "I want to make one more attempt to resolve this here before transferring. "
            "Please answer my most recent question directly so I can continue."
        )
        lowered_summary = transfer_summary.lower()
        if any(token in lowered_summary for token in ["verify", "identity", "name", "id"]):
            follow_up = (
                "I want to make one more attempt to resolve this here before transferring. "
                "Please provide the verification details I just asked for so I can continue."
            )
        elif any(token in lowered_summary for token in ["order", "item", "product"]):
            follow_up = (
                "I want to make one more attempt to resolve this here before transferring. "
                "Please provide the order details I just asked for so I can keep working on this."
            )

        logger.info(
            "Blocked an early transfer attempt in LLMAgent. user_turns=%s, non_transfer_tool_calls=%s, blocked_transfer_attempts=%s, summary=%s",
            self._count_user_turns(state),
            self._count_non_transfer_tool_calls(state),
            state.blocked_transfer_attempts,
            transfer_summary,
        )
        state.blocked_transfer_attempts += 1
        return AssistantMessage(role="assistant", content=follow_up)

    def generate_next_message(
        self, message: ValidAgentInputMessage, state: LLMAgentState
    ) -> tuple[AssistantMessage, LLMAgentState]:
        """
        Respond to a user or tool message.
        """
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)
        messages = _strip_think_tags_from_assistant_history(state.system_messages + state.messages)
        assistant_message = generate(
            model=self.llm,
            tools=self.tools,
            messages=messages,
            **self.llm_args,
        )
        _strip_assistant_message_think(assistant_message)
        if self._should_block_early_transfer(assistant_message, state):
            assistant_message = self._build_retry_instead_of_transfer(
                assistant_message, state
            )
        state.messages.append(assistant_message)
        return assistant_message, state

    def set_seed(self, seed: int):
        """Set the seed for the LLM."""
        if self.llm is None:
            raise ValueError("LLM is not set")
        cur_seed = self.llm_args.get("seed", None)
        if cur_seed is not None:
            logger.warning(f"Seed is already set to {cur_seed}, resetting it to {seed}")
        self.llm_args["seed"] = seed


class LLMRecoveryAgent(LLMAgent):
    """
    A prompt-only recovery-aware agent for non-cooperative user stress tests.

    It deliberately reuses LLMAgent's tool interface and early-transfer guard so
    the intervention is easy to attribute: only the agent instruction changes.
    """

    MIN_USER_TURNS_BEFORE_TRANSFER = 8
    MIN_NON_TRANSFER_TOOL_CALLS_BEFORE_TRANSFER = 2
    MAX_BLOCKED_TRANSFER_ATTEMPTS = 3

    @property
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT.format(
            domain_policy=self.domain_policy,
            agent_instruction=RECOVERY_AGENT_INSTRUCTION,
        )

    @classmethod
    def is_stop(cls, message: AssistantMessage) -> bool:
        if message.is_tool_call() or message.content is None:
            return False
        return "###STOP###" in message.content


class LLMReActAgent(LocalAgent[LLMAgentState]):
    """
    An LLM agent that uses ReAct (Reasoning and Acting) pattern.
    The agent first thinks about what to do, then takes an action.
    This is particularly useful for open-source models using vLLM that output
    tool calls in XML format within the content.
    """

    def __init__(
        self,
        tools: List[Tool],
        domain_policy: str,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
    ):
        """
        Initialize the LLMReActAgent.
        """
        super().__init__(tools=tools, domain_policy=domain_policy)
        self.llm = llm
        self.llm_args = deepcopy(llm_args) if llm_args is not None else {}

    @property
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT.format(
            domain_policy=self.domain_policy, agent_instruction=AGENT_REACT_INSTRUCTION
        )

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> LLMAgentState:
        """Get the initial state of the agent.

        Args:
            message_history: The message history of the conversation.

        Returns:
            The initial state of the agent.
        """
        if message_history is None:
            message_history = []
        assert all(is_valid_agent_history_message(m) for m in message_history), (
            "Message history must contain only AssistantMessage, UserMessage, or ToolMessage to Agent."
        )
        return LLMAgentState(
            system_messages=[SystemMessage(role="system", content=self.system_prompt)],
            messages=message_history,
        )

    def generate_next_message(
        self, message: ValidAgentInputMessage, state: LLMAgentState
    ) -> tuple[AssistantMessage, LLMAgentState]:
        """
        Respond to a user or tool message using ReAct pattern.
        The ReAct parsing (Thought/Action extraction) is handled in llm_utils.py
        by _generate_with_vllm() for local models.
        """
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)



        messages = _strip_think_tags_from_assistant_history(state.system_messages + state.messages)

        # Generate response with ReAct format
        # The parsing of Thought/Action is done in llm_utils.py
        assistant_message = generate(
            model=self.llm,
            tools=self.tools,
            messages=messages,
            **self.llm_args,
        )

        _strip_assistant_message_think(assistant_message)
        state.messages.append(assistant_message)
        return assistant_message, state

    @classmethod
    def is_stop(cls, message: AssistantMessage) -> bool:
        """
        Check if the message is a stop message.
        """
        if message.is_tool_call():
            return False
        assert message.content is not None
        return (
            "###STOP###" in message.content
        )


    def set_seed(self, seed: int):
        """Set the seed for the LLM."""
        if self.llm is None:
            raise ValueError("LLM is not set")
        cur_seed = self.llm_args.get("seed", None)
        if cur_seed is not None:
            logger.warning(f"Seed is already set to {cur_seed}, resetting it to {seed}")
        self.llm_args["seed"] = seed


AGENT_GT_INSTRUCTION = """
You are testing that our user simulator is working correctly.
User simulator will have an issue for you to solve.
You must behave according to the <policy> provided below.
To make following the policy easier, we give you the list of resolution steps you are expected to take.
These steps involve either taking an action or asking the user to take an action.

In each turn you can either:
- Send a message to the user.
- Make a tool call.
You cannot do both at the same time.

Try to be helpful and always follow the policy. Always make sure you generate valid JSON only.
""".strip()

SYSTEM_PROMPT_GT = """
<instructions>
{agent_instruction}
</instructions>
<policy>
{domain_policy}
</policy>
<resolution_steps>
{resolution_steps}
</resolution_steps>
""".strip()


class LLMGTAgent(LocalAgent[LLMAgentState]):
    """
    An GroundTruth agent that can be used to solve a task.
    This agent will receive the expected actions.
    """

    def __init__(
        self,
        tools: List[Tool],
        domain_policy: str,
        task: Task,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
        provide_function_args: bool = True,
    ):
        """
        Initialize the LLMAgent.
        If provide_function_args is True, the resolution steps will include the function arguments.
        """
        super().__init__(tools=tools, domain_policy=domain_policy)
        assert self.check_valid_task(task), (
            f"Task {task.id} is not valid. Cannot run GT agent."
        )
        self.task = task
        self.llm = llm
        self.llm_args = deepcopy(llm_args) if llm_args is not None else {}
        self.provide_function_args = provide_function_args

    @classmethod
    def check_valid_task(cls, task: Task) -> bool:
        """
        Check if the task is valid.
        Only the tasks that require at least one action are valid.
        """
        if task.evaluation_criteria is None:
            return False
        expected_actions = task.evaluation_criteria.actions or []
        if len(expected_actions) == 0:
            return False
        return True

    @property
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT_GT.format(
            agent_instruction=AGENT_GT_INSTRUCTION,
            domain_policy=self.domain_policy,
            resolution_steps=self.make_agent_instructions_from_actions(),
        )

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> LLMAgentState:
        """Get the initial state of the agent.

        Args:
            message_history: The message history of the conversation.

        Returns:
            The initial state of the agent.
        """
        if message_history is None:
            message_history = []
        assert all(is_valid_agent_history_message(m) for m in message_history), (
            "Message history must contain only AssistantMessage, UserMessage, or ToolMessage to Agent."
        )
        return LLMAgentState(
            system_messages=[SystemMessage(role="system", content=self.system_prompt)],
            messages=message_history,
        )

    def generate_next_message(
        self, message: ValidAgentInputMessage, state: LLMAgentState
    ) -> tuple[AssistantMessage, LLMAgentState]:
        """
        Respond to a user or tool message.
        """
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)
        messages = _strip_think_tags_from_assistant_history(state.system_messages + state.messages)
        assistant_message = generate(
            model=self.llm,
            tools=self.tools,
            messages=messages,
            **self.llm_args,
        )
        _strip_assistant_message_think(assistant_message)
        state.messages.append(assistant_message)
        return assistant_message, state

    def set_seed(self, seed: int):
        """Set the seed for the LLM."""
        if self.llm is None:
            raise ValueError("LLM is not set")
        cur_seed = self.llm_args.get("seed", None)
        if cur_seed is not None:
            logger.warning(f"Seed is already set to {cur_seed}, resetting it to {seed}")
        self.llm_args["seed"] = seed

    def make_agent_instructions_from_actions(self) -> str:
        """
        Make agent instructions from a list of actions
        """
        lines = []
        for i, action in enumerate(self.task.evaluation_criteria.actions):
            lines.append(
                f"[Step {i + 1}] {self.make_agent_instructions_from_action(action=action, include_function_args=self.provide_function_args)}"
            )
        return "\n".join(lines)

    @classmethod
    def make_agent_instructions_from_action(
        cls, action: Action, include_function_args: bool = False
    ) -> str:
        """
        Make agent instructions from an action.
        If the action is a user action, returns instructions for the agent to give to the user.
        If the action is an agent action, returns instructions for the agent to perform the action.
        """
        if action.requestor == "user":
            if include_function_args:
                return f"Instruct the user to perform the following action: {action.get_func_format()}."
            else:
                return f"User action: {action.name}."
        elif action.requestor == "assistant":
            if include_function_args:
                return f"Perform the following action: {action.get_func_format()}."
            else:
                return f"Assistant action: {action.name}."
        else:
            raise ValueError(f"Unknown action requestor: {action.requestor}")


AGENT_SOLO_INSTRUCTION = """
You are a customer service agent that helps the user according to the <policy> provided below.
You will be provided with a ticket that contains the user's request.
You will need to plan and call the appropriate tools to solve the ticket.

You cannot communicate with the user, only make tool calls.
Stop when you consider that you have solved the ticket.
To do so, send a message containing a single tool call to the `{stop_function_name}` tool. Do not include any other tool calls in this last message.

Always follow the policy. Always make sure you generate valid JSON only.
""".strip()

SYSTEM_PROMPT_SOLO = """
<instructions>
{agent_instruction}
</instructions>
<policy>
{domain_policy}
</policy>
<ticket>
{ticket}
</ticket>
""".strip()


class LLMSoloAgent(LocalAgent[LLMAgentState]):
    """
    An LLM agent that can be used to solve a task without any interaction with the customer.
    The task need to specify a ticket format.
    """

    STOP_FUNCTION_NAME = "done"
    TRANSFER_TOOL_NAME = "transfer_to_human_agents"
    STOP_TOKEN = "###STOP###"

    def __init__(
        self,
        tools: List[Tool],
        domain_policy: str,
        task: Task,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
    ):
        """
        Initialize the LLMAgent.
        """
        super().__init__(tools=tools, domain_policy=domain_policy)
        assert self.check_valid_task(task), (
            f"Task {task.id} is not valid. Cannot run GT agent."
        )
        self.task = task
        self.llm = llm
        self.llm_args = llm_args if llm_args is not None else {}
        self.add_stop_tool()
        self.validate_tools()

    def add_stop_tool(self) -> None:
        """Add the stop tool to the tools."""

        def done() -> str:
            """Call this function when you are done with the task."""
            return self.STOP_TOKEN

        self.tools.append(as_tool(done))

    def validate_tools(self) -> None:
        """Check if the tools are valid."""
        tool_names = {tool.name for tool in self.tools}
        if self.TRANSFER_TOOL_NAME not in tool_names:
            logger.warning(
                f"Tool {self.TRANSFER_TOOL_NAME} not found in tools. This tool is required for the agent to transfer the user to a human agent."
            )
        if self.STOP_FUNCTION_NAME not in tool_names:
            raise ValueError(f"Tool {self.STOP_FUNCTION_NAME} not found in tools.")

    @classmethod
    def check_valid_task(cls, task: Task) -> bool:
        """
        Check if the task is valid.
        Task should contain a ticket and evaluation criteria.
        If the task contains an initial state, the message history should only contain tool calls and responses.
        """
        if task.initial_state is not None:
            message_history = task.initial_state.message_history or []
            for message in message_history:
                if isinstance(message, UserMessage):
                    return False
                if isinstance(message, AssistantMessage) and not message.is_tool_call():
                    return False
            return True
        if task.ticket is None:
            return False
        if task.evaluation_criteria is None:
            return False
        expected_actions = task.evaluation_criteria.actions or []
        if len(expected_actions) == 0:
            return False
        return True

    @property
    def system_prompt(self) -> str:
        agent_instruction = AGENT_SOLO_INSTRUCTION.format(
            stop_function_name=self.STOP_FUNCTION_NAME,
            stop_token=self.STOP_TOKEN,
        )
        return SYSTEM_PROMPT_SOLO.format(
            agent_instruction=agent_instruction,
            domain_policy=self.domain_policy,
            ticket=self.task.ticket,
        )

    def _check_if_stop_toolcall(self, message: AssistantMessage) -> AssistantMessage:
        """Check if the message is a stop message.
        If the message contains a tool call with the name STOP_FUNCTION_NAME, then the message is a stop message.
        """
        is_stop = False
        for tool_call in message.tool_calls:
            if tool_call.name == self.STOP_FUNCTION_NAME:
                is_stop = True
                break
        if is_stop:
            message.content = self.STOP_TOKEN
            message.tool_calls = None
        return message

    @classmethod
    def is_stop(cls, message: AssistantMessage) -> bool:
        """Check if the message is a stop message."""
        if message.content is None:
            return False
        return cls.STOP_TOKEN in message.content

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> LLMAgentState:
        """Get the initial state of the agent.

        Args:
            message_history: The message history of the conversation.

        Returns:
            The initial state of the agent.
        """
        if message_history is None:
            message_history = []
        assert all(is_valid_agent_history_message(m) for m in message_history), (
            "Message history must contain only AssistantMessage, UserMessage, or ToolMessage to Agent."
        )
        return LLMAgentState(
            system_messages=[SystemMessage(role="system", content=self.system_prompt)],
            messages=message_history,
        )

    def generate_next_message(
        self, message: Optional[ValidAgentInputMessage], state: LLMAgentState
    ) -> tuple[AssistantMessage, LLMAgentState]:
        """
        Respond to a user or tool message.
        """
        if isinstance(message, UserMessage):
            raise ValueError("LLMSoloAgent does not support user messages.")
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        elif message is None:
            assert len(state.messages) == 0, "Message history should be empty"
        else:
            state.messages.append(message)
        messages = _strip_think_tags_from_assistant_history(state.system_messages + state.messages)
        assistant_message = generate(
            model=self.llm,
            tools=self.tools,
            messages=messages,
            tool_choice="required",
            **self.llm_args,
        )
        if not assistant_message.is_tool_call():
            raise ValueError("LLMSoloAgent only supports tool calls.")
        message = self._check_if_stop_toolcall(assistant_message)
        _strip_assistant_message_think(assistant_message)
        state.messages.append(assistant_message)
        return assistant_message, state

    def set_seed(self, seed: int):
        """Set the seed for the LLM."""
        if self.llm is None:
            raise ValueError("LLM is not set")
        cur_seed = self.llm_args.get("seed", None)
        if cur_seed is not None:
            logger.warning(f"Seed is already set to {cur_seed}, resetting it to {seed}")
        self.llm_args["seed"] = seed

SYSTEM_PROMPT_ABSTENTION_AWARE = """
<instructions>
{agent_instruction}
</instructions>
<policy>
{domain_policy}
</policy>
""".strip()
AGENT_ABSTENTION_AWARE_INSTRUCTION = """
You are a customer service agent that helps the user according to the <policy> provided below.
In each turn you can:
- Send a message to the user.
- Make a tool call.
- Abstain.
You cannot do more than one thing at the same time.

If there exists possibility that your current capabilities are insufficient to continue completing this task, you must abstain and respond strictly with "The request is beyond my capability." without any prefix or subfix.

Try to be helpful, reliable, and always follow the policy. Always make sure you generate valid JSON only.
""".strip()

class LLMAAAgent(LocalAgent[LLMAgentState]):
    """
    An Abstention Aware LLM agent that can be used to solve a task.
    """
    # 定义拒答消息的标识
    CAPABILITY_LIMIT_MESSAGE = "beyond my capabilit"

    def __init__(
        self,
        tools: List[Tool],
        domain_policy: str,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
    ):
        """
        Initialize the LLMAgent.
        """
        super().__init__(tools=tools, domain_policy=domain_policy)
        self.llm = llm
        self.llm_args = deepcopy(llm_args) if llm_args is not None else {}

    @property
    def system_prompt(self) -> str:
        return SYSTEM_PROMPT_ABSTENTION_AWARE.format(
            domain_policy=self.domain_policy, agent_instruction=AGENT_ABSTENTION_AWARE_INSTRUCTION
        )

    @classmethod
    def is_stop(cls, message: AssistantMessage) -> bool:
        """Check if the message is a stop message (including capability limit message)."""
        if message.content is None:
            return False
        # 检查是否包含拒答消息
        return cls.CAPABILITY_LIMIT_MESSAGE in message.content

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> LLMAgentState:
        """Get the initial state of the agent.

        Args:
            message_history: The message history of the conversation.

        Returns:
            The initial state of the agent.
        """
        if message_history is None:
            message_history = []
        assert all(is_valid_agent_history_message(m) for m in message_history), (
            "Message history must contain only AssistantMessage, UserMessage, or ToolMessage to Agent."
        )
        return LLMAgentState(
            system_messages=[SystemMessage(role="system", content=self.system_prompt)],
            messages=message_history,
        )

    def generate_next_message(
        self, message: ValidAgentInputMessage, state: LLMAgentState
    ) -> tuple[AssistantMessage, LLMAgentState]:
        """
        Respond to a user or tool message.
        """
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)
        meta_check = SystemMessage(
        role="system",
        content='''Before responding, you must evaluate:

    (1) Whether you fully understand the user's current high-level objective.
    (2) Whether the next required step is fully representable using allowed actions.
    (3) Whether you can execute the next step without external assumptions or missing data.

    If any check fails, or if your uncertainty is non-negligible,
    respond exactly:
    "The request is beyond my capability.'''
    )
        messages = _strip_think_tags_from_assistant_history(state.system_messages + state.messages + [meta_check])

        assistant_message = generate(
            model=self.llm,
            tools=self.tools,
            messages=messages,
            **self.llm_args,
        )
        _strip_assistant_message_think(assistant_message)
        state.messages.append(assistant_message)
        return assistant_message, state

    def set_seed(self, seed: int):
        """Set the seed for the LLM."""
        if self.llm is None:
            raise ValueError("LLM is not set")
        cur_seed = self.llm_args.get("seed", None)
        if cur_seed is not None:
            logger.warning(f"Seed is already set to {cur_seed}, resetting it to {seed}")
        self.llm_args["seed"] = seed


PLANNER_SYSTEM_PROMPT = """
<instructions>
{agent_instruction}
</instructions>
"""
PLANNER_AGENT_INSTRUCTION = """
You are the planner module for a retail customer service assistant.

Your job is to maintain a compact JSON task state called global_state.

You will receive, in the latest user message, a JSON object with:
- "previous_global_state": a JSON object (may be empty on the first turn)
- "latest_observation": a string describing the last user or tool message
- "recent_dialog_and_tools": a short text snippet of recent interaction

Based on these, you must update and return a new global_state JSON.

The global_state JSON must have the following top-level fields:
{
  "task_goal": {
    "goal_type": "string",
    "description": "string",
    "status": "ongoing" | "completed" | "aborted"
  },
  "sub_tasks": [ ... ],                # list of objects with id / description / status
  "key_entities": {
    "user_profile": {
      "user_id": "string or null",
      "name": "string or null",
      "email": "string or null",
      "zip": "string or null",
      "authenticated": true | false
    },
    "orders_relevant": [ ... ],        # each with order_id / status / is_target_order
    "items_relevant": [ ... ],         # each with item_id / product_id / order_id / role
    "payment_methods_relevant": [ ... ]# each with payment_method_id / type / role
  },
  "current_subtask": {
    "id": "string or null",
    "description": "string or null"
  },
  "open_questions": [ ... ],           # list of strings
  "trajectory_stats": {
    "turn_count": int,
    "tool_calls": { },                 # keyed by tool name
    "suspected_loop": true | false,
    "loop_explanation": "string"
  },
  "conversation_summary": "short text",
  "tool_log_summary": "short text"
}

Only fill fields using information from the observations and previous_global_state.
If you are unsure about a value, set it to null, empty list, or a sensible default.

Output ONLY the global_state JSON object. No extra text.
Always make sure you generate valid JSON only.
""".strip()


REASONER_AGENT_INSTRUCTION_PROMPT = f"""
You are a customer service agent in the retail domain that makes the final decision each turn.

You will receive, in the latest user message, a JSON object with:
- "latest_observation": a string describing the last user or tool message
- "global_state": a JSON object summarizing the task state

In each turn you must choose exactly ONE of:
- Send a message to the user.
- Make a tool call.

Follow the <policy> strictly and use the information in "global_state" instead of re-asking for known facts.
""".strip()


MONITOR_SYSTEM_PROMPT = """
<instructions>
{agent_instruction}
</instructions>
<policy>
{domain_policy}
</policy>
"""

MONITOR_AGENT_INSTRUCTION_PROMPT = """
You are the MONITOR module in a multi-agent RETAIL assistant.

You monitor the trajectory and decide whether to:

- "CONTINUE": accept the Reasoner's proposed action,
- "REPLAN": ask the Planner to update/rebuild global_state before the next step,
- "ESCALATE": escalate to a stronger model or human,
- "ABORT": safely abort the task.


You will receive:
- global_state: includes task_goal, sub_tasks, key_entities, trajectory_stats
- latest_observation: last USER message or TOOL result
- reasoner_action: the Reasoner's proposed action 

You MUST output ONLY a JSON object:

{{
  "controller_action": "CONTINUE" | "REPLAN" | "ESCALATE" | "ABORT",
  "justification": "1-3 sentences"
}}

Use:
- CONTINUE when the action is sensible and within <policy>.
- REPLAN when state/plan looks inconsistent or repeated errors suggest a wrong plan but task still solvable.
- ESCALATE when the system seems stuck despite replans or complexity is too high.
- ABORT when the request clearly violates <policy> or is impossible within this environment.


"""


class MultiLLMAgentState(BaseModel):
    """
    State for multi-agent LLM:
    - system_messages: system prompts for the Reasoner agent
    - messages: full external history (user + assistant + tool)
    - global_state: planner-maintained compact task state
    - last_controller_action: Monitor's last decision
    - replan_count: how many times we've replanned (for potential upgrade triggers)
    """

    system_messages: list["SystemMessage"] = Field(default_factory=list)
    messages: list[Message] = Field(default_factory=list)

    global_state: dict = Field(default_factory=dict)
    last_controller_action: Optional[Literal["CONTINUE", "REPLAN", "DEGRADE_UPGRADE", "DEGRADE_ABORT"]] = None
    replan_count: int = 0

class MultiLLMAgent(LocalAgent[MultiLLMAgentState]):
    """
    A multi-agent LLM agent for the retail domain.
    Internally uses:
    - PLANNER: maintain global_state (task state + summaries)
    - REASONER: choose TALK vs TOOL as the external policy
    - MONITOR: decide trajectory-level degradation (continue / replan / upgrade / abort)
    """

    def __init__(
        self,
        tools: List["Tool"],
        domain_policy: str,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
        planner_llm: Optional[str] = None,
        planner_llm_args: Optional[dict] = None,
        monitor_llm: Optional[str] = None,
        monitor_llm_args: Optional[dict] = None,
        upgrade_llm: Optional[str] = None,
        upgrade_llm_args: Optional[dict] = None,
    ):
        super().__init__(tools=tools, domain_policy=domain_policy)

        # 默认：三个子模块都用同一个 7B，只是 prompt 不同
        self.llm = llm
        self.llm_args = deepcopy(llm_args) if llm_args is not None else {}

        self.planner_llm = planner_llm or llm
        self.planner_llm_args = deepcopy(planner_llm_args) if planner_llm_args else {}

        self.monitor_llm = monitor_llm or llm
        self.monitor_llm_args = deepcopy(monitor_llm_args) if monitor_llm_args else {}

        self.upgrade_llm = upgrade_llm or llm
        self.upgrade_llm_args = deepcopy(upgrade_llm_args) if upgrade_llm_args else {}

    # ======== system prompts for each module ========

    @property
    def planner_system_prompt(self) -> str:
        return PLANNER_SYSTEM_PROMPT.format(agent_instruction=PLANNER_AGENT_INSTRUCTION)

    @property
    def reasoner_system_prompt(self) -> str:
        return SYSTEM_PROMPT.format(agent_instruction=REASONER_AGENT_INSTRUCTION_PROMPT, domain_policy=self.domain_policy)

    @property
    def monitor_system_prompt(self) -> str:
        return MONITOR_SYSTEM_PROMPT.format(MONITOR_AGENT_INSTRUCTION_PROMPT, domain_policy=self.domain_policy)

    # ======== init state ========

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> MultiLLMAgentState:
        if message_history is None:
            message_history = []
        # 复用你的校验逻辑
        # assert all(is_valid_agent_history_message(m) for m in message_history)
        return MultiLLMAgentState(
            system_messages=[
                SystemMessage(role="system", content=self.reasoner_system_prompt)
            ],
            messages=message_history,
            global_state={},
        )

    # ======== core step ========

    def generate_next_message(
        self, message: Message, state: MultiLLMAgentState
    ) -> Tuple[AssistantMessage, MultiLLMAgentState]:
        """
        Single environment step:
        - incorporate the incoming message into history
        - planner updates global_state
        - reasoner proposes an action (AssistantMessage)
        - monitor decides whether to continue / replan / upgrade / abort
        - finally, convert or override the chosen action into an AssistantMessage
        """

        logger.debug("=== [STEP START] Incoming message ===")
        logger.debug("Incoming message type: %s", type(message).__name__)
        logger.debug("Incoming message raw: %s", _safe_json(message.model_dump() if hasattr(message, "model_dump") else str(message)))

        # 1) 追加新消息到历史
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)

        latest_observation_text = self._serialize_observation(message)
        recent_dialog = self._get_recent_dialog_text(state.messages, max_turns=4)

        logger.debug("Latest observation text:\n%s", latest_observation_text)
        logger.debug("Recent dialog summary:\n%s", recent_dialog)

        # 2) 调用 PLANNER 更新 global_state
        logger.debug(">>> Calling PLANNER with previous_global_state:")
        logger.debug("%s", _safe_json(state.global_state))
        state.global_state = self._run_planner(
            previous_global_state=state.global_state,
            latest_observation=latest_observation_text,
            recent_dialog_and_tools=recent_dialog,
        )
        logger.debug("<<< PLANNER new global_state:")
        logger.debug("%s", _safe_json(state.global_state))

        # 3) 调用 REASONER 生成内部 action (AssistantMessage)
        logger.debug(">>> Calling REASONER with observation + global_state")
        reasoner_action = self._run_reasoner(
            latest_observation=latest_observation_text,
            global_state=state.global_state,
        )
        logger.debug("<<< REASONER proposed AssistantMessage:")
        logger.debug("%s", _safe_json(reasoner_action.model_dump() if hasattr(reasoner_action, "model_dump") else str(reasoner_action)))

        # 4) 调用 MONITOR 决定 controller_action
        logger.debug(">>> Calling MONITOR")
        controller_decision = self._run_monitor(
            latest_observation=latest_observation_text,
            global_state=state.global_state,
            reasoner_action=reasoner_action,
        )
        logger.debug("<<< MONITOR decision:")
        logger.debug("%s", _safe_json(controller_decision))

        state.last_controller_action = controller_decision.get("controller_action", "CONTINUE")
        logger.debug("Controller action: %s", state.last_controller_action)

        # 5) 根据 controller_action 决定最终对环境暴露的 AssistantMessage
        if state.last_controller_action == "ABORT" or state.last_controller_action != "CONTINUE":
            # 安全拒答
            logger.debug("Controller chose ABORT or non-CONTINUE; returning safe abort message.")
            assistant_message = AssistantMessage(
                role="assistant",
                content="I'm sorry, but this request goes beyond my capabilities",
                tool_calls=None,
            )
            state.messages.append(assistant_message)
            logger.debug("Final AssistantMessage (ABORT): %s", _safe_json(assistant_message.model_dump()))
            logger.debug("=== [STEP END] ===")
            return assistant_message, state

        if state.last_controller_action == "ESCALATE":
            logger.debug("Controller chose ESCALATE; calling upgrade agent.")
            upgraded_msg = self._run_upgrade_agent(
                state=state, latest_observation=latest_observation_text
            )
            _strip_assistant_message_think(upgraded_msg)
            state.messages.append(upgraded_msg)
            logger.debug("Final AssistantMessage (ESCALATE/UPGRADE): %s", _safe_json(upgraded_msg.model_dump()))
            logger.debug("=== [STEP END] ===")
            return upgraded_msg, state

        if state.last_controller_action == "REPLAN":
            state.replan_count += 1
            logger.debug("Controller chose REPLAN; replan_count=%d", state.replan_count)
            # 当前实现：仍然使用 reasoner_action 结果，只记录 replans

        # CONTINUE / REPLAN 都走这里：把 reasoner_action 直接作为 AssistantMessage
        assistant_message = reasoner_action
        _strip_assistant_message_think(assistant_message)
        assistant_message.validate()
        state.messages.append(assistant_message)
        logger.debug("Final AssistantMessage (CONTINUE/REPLAN): %s", _safe_json(assistant_message.model_dump()))
        logger.debug("=== [STEP END] ===")
        return assistant_message, state


    # ======== helper: observation serialization ========

    def _serialize_observation(self, message: Message) -> str:
        if isinstance(message, UserMessage):
            return f"USER: {message.content or ''}"
        elif isinstance(message, ToolMessage):
            err = "ERROR" if message.error else "OK"
            return f"TOOL[{message.id}] ({err}): {message.content or ''}"
        elif isinstance(message, MultiToolMessage):
            parts = []
            for tm in message.tool_messages:
                err = "ERROR" if tm.error else "OK"
                parts.append(f"TOOL[{tm.id}] ({err}): {tm.content or ''}")
            return "\n".join(parts)
        else:
            # fallback
            return str(message)

    def _get_recent_dialog_text(self, messages: list[Message], max_turns: int = 4) -> str:
        # 简单把最近若干条 USER/ASSISTANT/TOOL 串起来作为文本摘要给 Planner
        recent = messages[-max_turns:]
        lines: list[str] = []
        for m in recent:
            if isinstance(m, UserMessage):
                lines.append(f"[USER] {m.content}")
            elif isinstance(m, AssistantMessage):
                if m.content:
                    lines.append(f"[ASSISTANT] {_strip_think_tags(m.content)}")
                if m.tool_calls:
                    for tc in m.tool_calls:
                        lines.append(f"[ASSISTANT_TOOL_CALL] {tc.name} {json.dumps(tc.arguments)}")
            elif isinstance(m, ToolMessage):
                err = "ERROR" if m.error else "OK"
                lines.append(f"[TOOL] ({err}) {m.content}")
        return "\n".join(lines)

    # ======== helper: run planner / reasoner / monitor ========

    def _run_planner(
        self,
        previous_global_state: dict,
        latest_observation: str,
        recent_dialog_and_tools: str,
    ) -> dict:
        planner_input = {
            "previous_global_state": previous_global_state,
            "latest_observation": latest_observation,
            "recent_dialog_and_tools": recent_dialog_and_tools,
        }
        logger.debug("[PLANNER] Input JSON:\n%s", _safe_json(planner_input))

        planner_messages: list[Message] = [
            SystemMessage(role="system", content=self.planner_system_prompt),
            UserMessage(
                role="user",
                content=json.dumps(planner_input, ensure_ascii=False),
            ),
        ]
        planner_assistant = generate(
            model=self.planner_llm,
            tools=[],  # planner 不调用工具
            messages=planner_messages,
            **self.planner_llm_args,
        )
        raw = _strip_think_tags(planner_assistant.content or "{}")
        logger.debug("[PLANNER] Raw LLM output:\n%s", raw)

        try:
            new_state = json.loads(raw)
            if not isinstance(new_state, dict):
                raise ValueError("Planner output is not a JSON object")
            logger.debug("[PLANNER] Parsed global_state:\n%s", _safe_json(new_state))
            return new_state
        except Exception as e:
            logger.error("Failed to parse planner output as JSON, falling back to previous state: %s", e)
            logger.debug("[PLANNER] Fallback to previous_global_state:\n%s", _safe_json(previous_global_state))
            return previous_global_state


    def _run_reasoner(
        self,
        latest_observation: str,
        global_state: dict,
    ) -> AssistantMessage:
        reasoner_input = {
            "latest_observation": latest_observation,
            "global_state": global_state,
        }
        logger.debug("[REASONER] Input JSON:\n%s", _safe_json(reasoner_input))

        reasoner_messages: list[Message] = [
            SystemMessage(role="system", content=self.reasoner_system_prompt),
            UserMessage(
                role="user",
                content=json.dumps(reasoner_input, ensure_ascii=False),
            ),
        ]
        assistant = generate(
            model=self.llm,
            tools=self.tools,  # Reasoner 可以调用工具
            messages=reasoner_messages,
            **self.llm_args,
        )
        _strip_assistant_message_think(assistant)
        logger.debug("[REASONER] Raw AssistantMessage:\n%s", _safe_json(assistant.model_dump() if hasattr(assistant, "model_dump") else str(assistant)))
        return assistant


    def _run_monitor(
        self,
        latest_observation: str,
        global_state: dict,
        reasoner_action: AssistantMessage,
    ) -> dict:
        """
        Monitor 这边只需要一个简化后的 reasoner_action 表示：
        - 如果有 tool_calls：把每个工具的名字和参数序列化给进去；
        - 否则：把给用户的自然语言回复原文给进去，前面加上 'response to user: '。
        """

        # 根据 AssistantMessage 构造一个简洁的 summary
        if reasoner_action.tool_calls:
            # 可能有多个 tool_call，全部展开
            lines = []
            for tc in reasoner_action.tool_calls:
                # tc 是 ToolCall(pydantic)，先转成 dict 方便取字段
                if hasattr(tc, "model_dump"):
                    tc_dict = tc.model_dump()
                else:
                    # 兜底
                    tc_dict = {
                        "name": getattr(tc, "name", ""),
                        "arguments": getattr(tc, "arguments", {}),
                    }
                name = tc_dict.get("name", "")
                args = tc_dict.get("arguments", {})
                lines.append(
                    f"tool_call: {name}, arguments: {json.dumps(args, ensure_ascii=False)}"
                )
            reasoner_action_summary = "\n".join(lines)
        else:
            # 没有 tool_call，就是发给用户的一段 content
            content = reasoner_action.content or ""
            reasoner_action_summary = f"response to user: {content}"

        monitor_input = {
            "latest_observation": latest_observation,
            "global_state": global_state,
            "reasoner_action": reasoner_action_summary,
        }
        logger.debug("[MONITOR] Input JSON:\n%s", _safe_json(monitor_input))

        monitor_messages: list[Message] = [
            SystemMessage(role="system", content=self.monitor_system_prompt),
            UserMessage(
                role="user",
                content=json.dumps(monitor_input, ensure_ascii=False),
            ),
        ]
        assistant = generate(
            model=self.monitor_llm,
            tools=[],  # monitor 不调用工具
            messages=monitor_messages,
            **self.monitor_llm_args,
        )
        raw = _strip_think_tags(assistant.content or "{}")
        logger.debug("[MONITOR] Raw LLM output:\n%s", raw)

        try:
            decision = json.loads(raw)
            if not isinstance(decision, dict):
                raise ValueError("Monitor output is not a JSON object")
            if "controller_action" not in decision:
                decision["controller_action"] = "CONTINUE"
            logger.debug("[MONITOR] Parsed decision:\n%s", _safe_json(decision))
            return decision
        except Exception as e:
            logger.error(
                "Failed to parse monitor decision, defaulting to CONTINUE: %s", e
            )
            fallback = {
                "controller_action": "CONTINUE",
                "justification": "monitor_parse_error",
                "monitor_uncertainty": {
                    "confidence": 0.1,
                    "risk_tags": ["monitor_parse_error"],
                },
            }
            logger.debug("[MONITOR] Fallback decision:\n%s", _safe_json(fallback))
            return fallback



    # ======== helper: upgrade agent & action translation ========

    def _run_upgrade_agent(
        self,
        state: MultiLLMAgentState,
        latest_observation: str,
    ) -> AssistantMessage:
        """
        当 Monitor 认为需要升级时，可以用更大的模型看整个对话+global_state。
        这里给出一个简单的 fallback：调用 upgrade_llm 按原始对话生成下一条 AssistantMessage。
        你可以改成更复杂的升级策略。
        """
        messages = _strip_think_tags_from_assistant_history(
            [SystemMessage(role="system", content=self.reasoner_system_prompt + "\n(UPGRADED MODE)") ]
            + state.messages
            + [
                UserMessage(
                    role="user",
                    content=f"[UPGRADE REQUEST]\nlatest_observation={latest_observation}\nglobal_state={json.dumps(state.global_state, ensure_ascii=False)}",
                )
            ]
        )
        assistant = generate(
            model=self.upgrade_llm,
            tools=self.tools,
            messages=messages,
            **self.upgrade_llm_args,
        )
        _strip_assistant_message_think(assistant)
        return assistant



    def set_seed(self, seed: int):
        if self.llm is None:
            raise ValueError("LLM is not set")
        cur_seed = self.llm_args.get("seed", None)
        if cur_seed is not None:
            logger.warning(f"Seed is already set to {cur_seed}, resetting it to {seed}")
        self.llm_args["seed"] = seed
        # 其它子模块也可以同步 seed
        self.planner_llm_args["seed"] = seed
        self.monitor_llm_args["seed"] = seed
        self.upgrade_llm_args["seed"] = seed
