import json
import re
from typing import Any, Optional

import litellm
from litellm import completion, completion_cost
from litellm.caching.caching import Cache
from litellm.main import ModelResponse, Usage
from loguru import logger

from tau2.config import (
    DEFAULT_LLM_CACHE_TYPE,
    DEFAULT_MAX_RETRIES,
    LLM_CACHE_ENABLED,
    LOCAL_MODEL_PRICING_RMB,
    REDIS_CACHE_TTL,
    REDIS_CACHE_VERSION,
    REDIS_HOST,
    REDIS_PASSWORD,
    REDIS_PORT,
    REDIS_PREFIX,
    RMB_TO_USD_EXCHANGE_RATE,
    USE_LANGFUSE,
)
from tau2.data_model.message import (
    AssistantMessage,
    Message,
    SystemMessage,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from tau2.environment.tool import Tool
from tau2.utils.vllm_client import VLLMClient, is_local_model

# litellm._turn_on_debug()

if USE_LANGFUSE:
    # set callbacks
    litellm.success_callback = ["langfuse"]
    litellm.failure_callback = ["langfuse"]

litellm.drop_params = True

if LLM_CACHE_ENABLED:
    if DEFAULT_LLM_CACHE_TYPE == "redis":
        logger.info(f"LiteLLM: Using Redis cache at {REDIS_HOST}:{REDIS_PORT}")
        litellm.cache = Cache(
            type=DEFAULT_LLM_CACHE_TYPE,
            host=REDIS_HOST,
            port=REDIS_PORT,
            password=REDIS_PASSWORD,
            namespace=f"{REDIS_PREFIX}:{REDIS_CACHE_VERSION}:litellm",
            ttl=REDIS_CACHE_TTL,
        )
    elif DEFAULT_LLM_CACHE_TYPE == "local":
        logger.info("LiteLLM: Using local cache")
        litellm.cache = Cache(
            type="local",
            ttl=REDIS_CACHE_TTL,
        )
    else:
        raise ValueError(
            f"Invalid cache type: {DEFAULT_LLM_CACHE_TYPE}. Should be 'redis' or 'local'"
        )
    litellm.enable_cache()
else:
    logger.info("LiteLLM: Cache is disabled")
    litellm.disable_cache()


ALLOW_SONNET_THINKING = False

if not ALLOW_SONNET_THINKING:
    logger.warning("Sonnet thinking is disabled")


def _parse_ft_model_name(model: str) -> str:
    """
    Parse the ft model name from the litellm model name.
    e.g: "ft:gpt-4.1-mini-2025-04-14:sierra::BSQA2TFg" -> "gpt-4.1-mini-2025-04-14"
    """
    pattern = r"ft:(?P<model>[^:]+):(?P<provider>\w+)::(?P<id>\w+)"
    match = re.match(pattern, model)
    if match:
        return match.group("model")
    else:
        return model


def get_response_cost(response: ModelResponse) -> float:
    """
    Get the cost of the response from the litellm completion.
    """
    response.model = _parse_ft_model_name(
        response.model
    )  # FIXME: Check Litellm, passing the model to completion_cost doesn't work.
    try:
        cost = completion_cost(completion_response=response)
    except Exception as e:
        logger.error(e)
        return 0.0
    return cost


def get_response_usage(response: ModelResponse) -> Optional[dict]:
    usage: Optional[Usage] = response.get("usage")
    if usage is None:
        return None
    return {
        "completion_tokens": usage.completion_tokens,
        "prompt_tokens": usage.prompt_tokens,
    }


def to_tau2_messages(
    messages: list[dict], ignore_roles: set[str] = set()
) -> list[Message]:
    """
    Convert a list of messages from a dictionary to a list of Tau2 messages.
    """
    tau2_messages = []
    for message in messages:
        role = message["role"]
        if role in ignore_roles:
            continue
        if role == "user":
            tau2_messages.append(UserMessage(**message))
        elif role == "assistant":
            tau2_messages.append(AssistantMessage(**message))
        elif role == "tool":
            tau2_messages.append(ToolMessage(**message))
        elif role == "system":
            tau2_messages.append(SystemMessage(**message))
        else:
            raise ValueError(f"Unknown message type: {role}")
    return tau2_messages


def to_litellm_messages(messages: list[Message]) -> list[dict]:
    """
    Convert a list of Tau2 messages to a list of litellm messages.
    """
    litellm_messages = []
    for message in messages:
        if isinstance(message, UserMessage):
            litellm_messages.append({"role": "user", "content": message.content})
        elif isinstance(message, AssistantMessage):
            tool_calls = None
            if message.is_tool_call():
                tool_calls = [
                    {
                        "id": tc.id,
                        "name": tc.name,
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments),
                        },
                        "type": "function",
                    }
                    for tc in message.tool_calls
                ]
            litellm_messages.append(
                {
                    "role": "assistant",
                    "content": message.content,
                    "tool_calls": tool_calls,
                }
            )
        elif isinstance(message, ToolMessage):
            litellm_messages.append(
                {
                    "role": "tool",
                    "content": message.content,
                    "tool_call_id": message.id,
                }
            )
        elif isinstance(message, SystemMessage):
            litellm_messages.append({"role": "system", "content": message.content})
    return litellm_messages


def generate(
    model: str,
    messages: list[Message],
    tools: Optional[list[Tool]] = None,
    tool_choice: Optional[str] = None,
    role: Optional[str] = "agent",
    **kwargs: Any,
) -> UserMessage | AssistantMessage:
    """
    Generate a response from the model.

    Args:
        model: The model to use.
        messages: The messages to send to the model.
        tools: The tools to use.
        tool_choice: The tool choice to use.
        **kwargs: Additional arguments to pass to the model.

    Returns: A tuple containing the message and the cost.
    """
    # Check if this is a local vLLM model
    if is_local_model(model):
        return _generate_with_vllm(
            model=model,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            role=role,
            **kwargs,
        )

    # Use litellm for remote models
    if kwargs.get("num_retries") is None:
        kwargs["num_retries"] = DEFAULT_MAX_RETRIES

    if model.startswith("claude") and not ALLOW_SONNET_THINKING:
        kwargs["thinking"] = {"type": "disabled"}
    litellm_messages = to_litellm_messages(messages)
    tools = [tool.openai_schema for tool in tools] if tools else None
    if tools and tool_choice is None:
        tool_choice = "auto"
    try:
        response = completion(
            model=model,
            messages=litellm_messages,
            tools=tools,
            tool_choice=tool_choice,
            **kwargs,
        )
    except Exception as e:
        logger.error(e)
        raise e
    cost = get_response_cost(response)
    usage = get_response_usage(response)
    response = response.choices[0]
    try:
        finish_reason = response.finish_reason
        if finish_reason == "length":
            logger.warning("Output might be incomplete due to token limit!")
    except Exception as e:
        logger.error(e)
        raise e
    assert response.message.role == "assistant", (
        "The response should be an assistant message"
    )
    content = response.message.content
    tool_calls = response.message.tool_calls or []
    tool_calls = [
        ToolCall(
            id=tool_call.id,
            name=tool_call.function.name,
            arguments=json.loads(tool_call.function.arguments),
        )
        for tool_call in tool_calls
    ]
    tool_calls = tool_calls or None

    message = AssistantMessage(
        role="assistant",
        content=content,
        tool_calls=tool_calls,
        cost=cost,
        usage=usage,
        raw_data=response.to_dict(),
    )
    return message


def _compute_local_model_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """
    Compute cost for local models based on token usage using RMB pricing.
    """
    pricing = LOCAL_MODEL_PRICING_RMB.get(model)
    if pricing is None:
        logger.warning(f"No pricing information for local model {model}. Defaulting cost to 0.")
        return 0.0
    prompt_rate_rmb = pricing.get("prompt", 0.0)
    completion_rate_rmb = pricing.get("completion", 0.0)
    cost_rmb = (prompt_tokens / 1000) * prompt_rate_rmb + (completion_tokens / 1000) * completion_rate_rmb
    cost_usd = cost_rmb * RMB_TO_USD_EXCHANGE_RATE
    return float(cost_usd)


def _safe_json_loads_recursive(s: str, max_depth: int = 2):
    """
    尝试最多 max_depth 次 json.loads，处理类似
    s = "{\"name\": \"...\", \"arguments\": {...}}"
    这种“字符串里再包了一层 JSON”的情况。
    """
    text = s.strip()
    for _ in range(max_depth):
        try:
            obj = json.loads(text)
        except Exception:
            return None

        # 如果解出来还是字符串，并且长得像 JSON，就再解一层
        if isinstance(obj, str):
            stripped = obj.strip()
            if stripped.startswith(("{", "[")):
                text = stripped
                continue
        return obj
    return obj


def parse_tool_calls_from_content(content: str) -> Optional[list[ToolCall]]:
    """
    Parse tool calls from content.

    兼容两类情况：

    1) XML 格式：
       <tool_call>
       {"name": "get_reservation_details", "arguments": {"reservation_id": "B123456"}}
       </tool_call>
       （支持多个）

    2) 纯 JSON / JSON 字符串：
       {"name": "find_user_id_by_name_zip", "arguments": {...}}
       或
       [{"name": "...", "arguments": {...}}, {...}]
       或这些形式再包一层字符串。

    Args:
        content: The content string that may contain tool calls

    Returns:
        List of ToolCall objects if found, None otherwise
    """
    if not content:
        return None

    text = content.strip()

    # ------- Case 1: 先按你原来的 XML 格式来匹配 -------
    pattern = r'<tool_call>\s*(.*?)\s*</tool_call>'
    matches = re.findall(pattern, text, re.DOTALL | re.IGNORECASE)

    if matches:
        tool_calls: list[ToolCall] = []
        for i, match in enumerate(matches):
            inner = match.strip()
            # 这里用递归 JSON 解析，兼容再包一层字符串的情况
            tool_data = _safe_json_loads_recursive(inner)
            if not isinstance(tool_data, dict):
                # 也有可能是 list[dict]
                if isinstance(tool_data, list):
                    objs = tool_data
                else:
                    # 解析失败就跳过
                    continue
            else:
                objs = [tool_data]

            for j, obj in enumerate(objs):
                if not isinstance(obj, dict):
                    continue
                if "name" not in obj:
                    logger.warning(f"Tool call missing 'name' field: {str(obj)[:100]}")
                    continue

                arguments = obj.get("arguments", {})
                # arguments 也可能是字符串，再解一层
                import ast

                if isinstance(arguments, str):
                    # 先 JSON，再 ast 兜底
                    args_obj = _safe_json_loads_recursive(arguments)
                    if args_obj is None:
                        try:
                            args_obj = ast.literal_eval(arguments)
                        except Exception:
                            pass
                    if isinstance(args_obj, dict):
                        arguments = args_obj

                tool_call = ToolCall(
                    # 保留你原来的 ID 风格，便于兼容
                    id=obj.get("id") or f"call_{i}_{abs(hash(match)) % 100000}",
                    name=obj["name"],
                    arguments=arguments,
                )
                tool_calls.append(tool_call)

        return tool_calls if tool_calls else None

    # ------- Case 2: 没有 XML 标签时，尝试当成纯 JSON 来解析 -------
    obj = _safe_json_loads_recursive(text)
    if obj is None:
        return None

    tool_calls: list[ToolCall] = []

    # 统一成 list 处理
    if isinstance(obj, dict):
        objs = [obj]
    elif isinstance(obj, list):
        objs = obj
    else:
        return None

    for i, o in enumerate(objs):
        if not isinstance(o, dict):
            continue
        name = o.get("name")
        if not name:
            logger.warning(f"Tool call JSON missing 'name' field: {str(o)[:100]}")
            continue

        arguments = o.get("arguments", {})
        if isinstance(arguments, str):
            args_obj = _safe_json_loads_recursive(arguments)
            if args_obj is not None:
                arguments = args_obj

        tool_call = ToolCall(
            id=o.get("id") or f"call_json_{i}_{abs(hash(json.dumps(o, sort_keys=True))) % 100000}",
            name=name,
            arguments=arguments,
        )
        tool_calls.append(tool_call)

    return tool_calls if tool_calls else None


def _generate_with_vllm(
    model: str,
    messages: list[Message],
    tools: Optional[list[Tool]] = None,
    tool_choice: Optional[str] = None,
    role: Optional[str] = "agent",
    **kwargs: Any,
) -> UserMessage | AssistantMessage:
    """
    Generate a response using vLLM for local models.

    Args:
        model: The model name (must be in LOCAL_MODEL_PATHS).
        messages: The messages to send to the model.
        tools: The tools to use.
        tool_choice: The tool choice to use.
        **kwargs: Additional arguments to pass to the model.

    Returns:
        An AssistantMessage with the response.
    """
    logger.info(f"Using vLLM for local model: {model}")
    
    # Initialize vLLM client
    vllm_client = VLLMClient(model_name=model, role=role)
    logger.info(
        f"vLLM client for {model}: api_base={vllm_client.api_base}, "
        f"model_id={vllm_client.vllm_model_id}"
    )
    
    # Convert messages to OpenAI format
    litellm_messages = to_litellm_messages(messages)
    
    # Convert tools to OpenAI format
    openai_tools = [tool.openai_schema for tool in tools] if tools else None
    if openai_tools and tool_choice is None:
        tool_choice = "auto"
    
    # Extract common parameters
    temperature = kwargs.get("temperature", 0.0)
    max_tokens = kwargs.get("max_tokens")
    
    # Prepare kwargs for vLLM (remove litellm-specific and unsupported params)
    # Note: seed is filtered out in vllm_client as vLLM may not support it
    vllm_kwargs = {}
    # max_tokens is passed directly to completion(), not in kwargs
    
    # Make the request
    try:
        response_dict = vllm_client.completion(
            messages=litellm_messages,
            tools=openai_tools,
            tool_choice=tool_choice,
            temperature=temperature,
            **vllm_kwargs,
        )
    except Exception as e:
        logger.error(f"vLLM request failed: {e}")
        raise e
    
    # Extract response data (vLLM returns OpenAI-compatible format)
    choice_data = response_dict["choices"][0]
    message_data = choice_data["message"]
    usage_data = response_dict.get("usage", {})
    
    # Extract usage info
    usage = {
        "completion_tokens": usage_data.get("completion_tokens", 0),
        "prompt_tokens": usage_data.get("prompt_tokens", 0),
    }
    
    # Estimate cost for local models using pricing config
    cost = _compute_local_model_cost(
        model=model,
        prompt_tokens=usage["prompt_tokens"],
        completion_tokens=usage["completion_tokens"],
    )
    
    finish_reason = choice_data.get("finish_reason", "stop")
    if finish_reason == "length":
        logger.warning("Output might be incomplete due to token limit!")
    
    assert message_data.get("role") == "assistant", (
        "The response should be an assistant message"
    )
    
    content = message_data.get("content")
    tool_calls = None
    original_content = content  # Keep original for raw_data
    
    # Check if content is in ReAct format (Thought: ... Action: ...)
    thought = None
    action = None
    if content:
        thought_pattern = r'Thought\s*:\s*(.*?)(?=Action\s*:|$)'
        action_pattern = r'Action\s*:\s*(.*?)$'
        thought_match = re.search(thought_pattern, content, re.DOTALL | re.IGNORECASE)
        action_match = re.search(action_pattern, content, re.DOTALL | re.IGNORECASE)
        
        if thought_match or action_match:
            # ReAct format detected
            thought = thought_match.group(1).strip() if thought_match else None
            action = action_match.group(1).strip() if action_match else None
            logger.debug(f"Detected ReAct format in response. Thought: {thought is not None}, Action: {action is not None}")
            
            # Use Action as the content to process
            if action:
                content = action
            else:
                logger.warning("ReAct format detected but no Action found. Using original content.")
                content = original_content
    
    # First, try to get tool calls from standard format
    if message_data.get("tool_calls"):
        tool_calls = [
            ToolCall(
                id=tc.get("id", ""),
                name=tc["function"]["name"],
                arguments=json.loads(tc["function"]["arguments"]),
            )
            for tc in message_data["tool_calls"]
        ]
    
    # If no standard tool calls, try to parse from content (XML format or Action from ReAct)
    # This handles cases where vLLM doesn't support native tool calling
    if not tool_calls and content:
        parsed_tool_calls = parse_tool_calls_from_content(content)
        if parsed_tool_calls:
            tool_calls = parsed_tool_calls
            # If we found tool calls in content, remove them from content
            # and set content to None (tool calls should not have text content)
            content = None
            logger.debug(f"Parsed {len(tool_calls)} tool calls from content")
    
    # Prepare raw_data with ReAct information if applicable
    raw_data = dict(choice_data)
    if thought is not None or action is not None:
        raw_data["react_thought"] = thought
        raw_data["react_action"] = action
        raw_data["original_content"] = original_content
    
    message = AssistantMessage(
        role="assistant",
        content=content,
        tool_calls=tool_calls,
        cost=cost,
        usage=usage,
        raw_data=raw_data,
    )
    return message


def get_cost(messages: list[Message]) -> tuple[float, float] | None:
    """
    Get the cost of the interaction between the agent and the user.
    Returns None if any message has no cost.
    """
    agent_cost = 0
    user_cost = 0
    for message in messages:
        if isinstance(message, ToolMessage):
            continue
        if message.cost is not None:
            if isinstance(message, AssistantMessage):
                agent_cost += message.cost
            elif isinstance(message, UserMessage):
                user_cost += message.cost
        else:
            logger.warning(f"Message {message.role}: {message.content} has no cost")
            return None
    return agent_cost, user_cost


def get_token_usage(messages: list[Message]) -> dict:
    """
    Get the token usage of the interaction between the agent and the user.
    """
    usage = {"completion_tokens": 0, "prompt_tokens": 0}
    for message in messages:
        if isinstance(message, ToolMessage):
            continue
        if message.usage is None:
            logger.warning(f"Message {message.role}: {message.content} has no usage")
            continue
        usage["completion_tokens"] += message.usage["completion_tokens"]
        usage["prompt_tokens"] += message.usage["prompt_tokens"]
    return usage
