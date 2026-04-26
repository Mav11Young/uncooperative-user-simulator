import os
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Optional

from tau2.agent.base import BaseAgent
from tau2.agent.llm_agent import LLMAAAgent, LLMAgent, LLMGTAgent, LLMReActAgent
from tau2.data_model.message import (
    AssistantMessage,
    Message,
    MultiToolMessage,
    ToolMessage,
    UserMessage,
)
from tau2.data_model.tasks import Task
from tau2.environment.environment import Environment
from tau2.orchestrator.orchestrator import DEFAULT_FIRST_AGENT_MESSAGE
from tau2.registry import registry


@dataclass
class TauBenchAgentRuntime:
    environment: Environment
    agent: BaseAgent
    agent_state: Any
    num_errors: int = 0


def setup_agent_backend_env(
    backend: str,
    agent_vllm_url: str,
    openai_api_base: Optional[str],
    openai_api_key: Optional[str],
) -> None:
    normalized_backend = backend.lower().strip()
    if normalized_backend == "vllm":
        os.environ["VLLM_API_BASE_AGENT"] = agent_vllm_url.rstrip("/")
        return

    if normalized_backend == "openai":
        if openai_api_base:
            os.environ["OPENAI_API_BASE"] = openai_api_base.rstrip("/")
        if openai_api_key:
            os.environ["OPENAI_API_KEY"] = openai_api_key
        return

    raise ValueError(f"Unsupported agent backend: {backend}")


def build_agent_runtime(
    domain: str,
    task: Task,
    agent_implementation: str,
    agent_llm: str,
    agent_llm_args: dict[str, Any],
) -> tuple[TauBenchAgentRuntime, AssistantMessage]:
    env_constructor = registry.get_env_constructor(domain)
    environment = env_constructor()

    initial_state = task.initial_state
    initialization_data = (
        initial_state.initialization_data if initial_state is not None else None
    )
    initialization_actions = (
        initial_state.initialization_actions if initial_state is not None else None
    )
    message_history = (
        deepcopy(initial_state.message_history)
        if initial_state is not None and initial_state.message_history is not None
        else []
    )
    environment.set_state(
        initialization_data=initialization_data,
        initialization_actions=initialization_actions,
        message_history=message_history,
    )

    AgentConstructor = registry.get_agent_constructor(agent_implementation)
    if issubclass(AgentConstructor, LLMAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=agent_llm,
            llm_args=deepcopy(agent_llm_args),
        )
    elif issubclass(AgentConstructor, LLMReActAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=agent_llm,
            llm_args=deepcopy(agent_llm_args),
        )
    elif issubclass(AgentConstructor, LLMGTAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=agent_llm,
            llm_args=deepcopy(agent_llm_args),
            task=task,
        )
    elif issubclass(AgentConstructor, LLMAAAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=agent_llm,
            llm_args=deepcopy(agent_llm_args),
            task=task,
        )
    else:
        raise ValueError(
            f"Unsupported agent implementation for session manager: {agent_implementation}"
        )

    first_agent_message = deepcopy(DEFAULT_FIRST_AGENT_MESSAGE)
    agent_state = agent.get_init_state(message_history=[first_agent_message])
    environment.sync_tools()

    runtime = TauBenchAgentRuntime(
        environment=environment,
        agent=agent,
        agent_state=agent_state,
        num_errors=0,
    )
    return runtime, first_agent_message


def run_agent_until_user_visible_message(
    runtime: TauBenchAgentRuntime,
    incoming_user_message: UserMessage,
    max_hops: int = 32,
) -> tuple[list[Message], bool]:
    """
    Mirror orchestrator's USER->AGENT and AGENT<->ENV loop for one user turn.

    Returns:
        emitted_messages: ordered list of messages emitted internally this cycle
        done: whether agent emitted stop token
    """
    emitted: list[Message] = []
    next_input: Message = incoming_user_message
    for _ in range(max_hops):
        assistant_msg, runtime.agent_state = runtime.agent.generate_next_message(
            next_input,
            runtime.agent_state,
        )
        assistant_msg.validate()
        emitted.append(assistant_msg)

        if runtime.agent.is_stop(assistant_msg):
            runtime.environment.sync_tools()
            return emitted, True

        if not assistant_msg.is_tool_call():
            runtime.environment.sync_tools()
            return emitted, False

        tool_messages: list[ToolMessage] = []
        for tool_call in assistant_msg.tool_calls:
            tool_msg = runtime.environment.get_response(tool_call)
            if tool_msg.error:
                runtime.num_errors += 1
            tool_messages.append(tool_msg)
        emitted.extend(tool_messages)
        if len(tool_messages) == 1:
            next_input = tool_messages[0]
        else:
            next_input = MultiToolMessage(role="tool", tool_messages=tool_messages)
        runtime.environment.sync_tools()

    raise RuntimeError(
        f"Agent tool loop exceeded max_hops={max_hops}. Potential infinite tool-call loop."
    )

