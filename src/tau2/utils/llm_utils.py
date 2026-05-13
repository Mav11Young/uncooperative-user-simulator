import json
import re
import time
from copy import deepcopy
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


_THINK_BLOCK_RE = re.compile(r"\s*<think\b[^>]*>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_BLOCK_RE = re.compile(r"\s*<think\b[^>]*>.*\Z", re.DOTALL | re.IGNORECASE)


def _strip_thinking_content(content: Any) -> Any:
    if not isinstance(content, str) or "<think" not in content.lower():
        return content
    stripped = _THINK_BLOCK_RE.sub("", content).lstrip("\n")
    stripped = _UNCLOSED_THINK_BLOCK_RE.sub("", stripped).lstrip("\n")
    return stripped


def _copy_message_with_content(message: Message, content: Any) -> Message:
    if content == getattr(message, "content", None):
        return message
    if hasattr(message, "model_copy"):
        return message.model_copy(update={"content": content})
    return message.copy(update={"content": content})


def _strip_thinking_from_messages(messages: list[Message]) -> list[Message]:
    out: list[Message] = []
    stripped_count = 0
    stripped_chars = 0
    for message in messages:
        if isinstance(message, AssistantMessage):
            original = getattr(message, "content", None)
            content = _strip_thinking_content(original)
            if content != original:
                stripped_count += 1
                if isinstance(original, str) and isinstance(content, str):
                    stripped_chars += len(original) - len(content)
                message = _copy_message_with_content(message, content)
        out.append(message)
    if stripped_count:
        logger.warning(
            "Stripped Qwen-style <think> blocks from {} assistant history messages ({} chars removed) before LLM call.",
            stripped_count,
            stripped_chars,
        )
    return out


def _strip_thinking_from_raw_data(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _strip_thinking_from_raw_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_strip_thinking_from_raw_data(item) for item in value]
    return _strip_thinking_content(value)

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
    If the model is not in litellm's pricing map, returns 0.0 and logs a short warning.
    """
    response.model = _parse_ft_model_name(
        response.model
    )  # FIXME: Check Litellm, passing the model to completion_cost doesn't work.
    try:
        cost = completion_cost(completion_response=response)
    except Exception as e:
        err_msg = str(e).lower()
        if "isn't mapped" in err_msg or "not mapped" in err_msg or "model_prices" in err_msg:
            logger.warning(
                f"Model '{getattr(response, 'model', 'unknown')}' has no pricing in litellm; cost set to 0.0."
            )
        else:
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
                    "content": _strip_thinking_content(message.content),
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


def _estimate_text_tokens(text: Optional[str]) -> int:
    if not text:
        return 0
    # Conservative enough for Qwen/OpenAI-compatible serving without pulling a
    # tokenizer into this hot path.
    return max(1, len(str(text)) // 3)


def _estimate_message_tokens(message: Message) -> int:
    total = 4 + _estimate_text_tokens(getattr(message, "content", None))
    if isinstance(message, AssistantMessage) and message.tool_calls:
        for tool_call in message.tool_calls:
            total += _estimate_text_tokens(tool_call.name)
            total += _estimate_text_tokens(json.dumps(tool_call.arguments, ensure_ascii=False))
    return total


def _estimate_history_tokens(messages: list[Message]) -> int:
    return sum(_estimate_message_tokens(message) for message in messages)


def _truncate_text_middle(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 64:
        return text[:limit]
    keep = max(16, (limit - 32) // 2)
    return text[:keep] + "\n...[trimmed]...\n" + text[-keep:]


def _truncate_message_for_context(
    message: Message,
    *,
    max_content_chars: int,
    max_tool_chars: int,
) -> Message:
    cloned = deepcopy(message)
    content = getattr(cloned, "content", None)
    if isinstance(content, str):
        limit = max_tool_chars if isinstance(cloned, ToolMessage) else max_content_chars
        cloned.content = _truncate_text_middle(content, limit)
    return cloned


def _segment_messages_for_context_trim(
    messages: list[Message],
) -> tuple[list[Message], list[list[Message]]]:
    prefix: list[Message] = []
    rest: list[Message] = []
    seen_non_system = False
    for message in messages:
        if isinstance(message, SystemMessage) and not seen_non_system:
            prefix.append(message)
        else:
            seen_non_system = True
            rest.append(message)

    segments: list[list[Message]] = []
    current: list[Message] = []
    for message in rest:
        if isinstance(message, UserMessage) and current:
            segments.append(current)
            current = [message]
        else:
            current.append(message)
    if current:
        segments.append(current)
    return prefix, segments


def _trim_messages_to_context_budget(
    messages: list[Message],
    *,
    max_input_tokens: int,
    max_content_chars: int,
    max_tool_chars: int,
) -> tuple[list[Message], dict[str, int | bool]]:
    original_tokens = _estimate_history_tokens(messages)
    if max_input_tokens <= 0:
        return messages, {
            "trimmed": False,
            "estimated_tokens_before": original_tokens,
            "estimated_tokens_after": original_tokens,
            "dropped_segments": 0,
        }

    prefix, segments = _segment_messages_for_context_trim(messages)
    prefix_tokens = _estimate_history_tokens(prefix)
    kept_reversed: list[list[Message]] = []
    running_tokens = prefix_tokens
    dropped_segments = 0

    for segment in reversed(segments):
        trimmed_segment = [
            _truncate_message_for_context(
                message,
                max_content_chars=max_content_chars,
                max_tool_chars=max_tool_chars,
            )
            for message in segment
        ]
        segment_tokens = _estimate_history_tokens(trimmed_segment)
        if running_tokens + segment_tokens <= max_input_tokens or not kept_reversed:
            kept_reversed.append(trimmed_segment)
            running_tokens += segment_tokens
        else:
            dropped_segments += 1

    trimmed_messages = prefix + [
        message for segment in reversed(kept_reversed) for message in segment
    ]
    trimmed_tokens = _estimate_history_tokens(trimmed_messages)
    return trimmed_messages, {
        "trimmed": trimmed_messages != messages,
        "estimated_tokens_before": original_tokens,
        "estimated_tokens_after": trimmed_tokens,
        "dropped_segments": dropped_segments,
    }


def _extract_context_window(error_text: str) -> Optional[tuple[int, int]]:
    match = re.search(
        r"maximum context length is\s+(\d+)\s+tokens.*requested\s+(\d+)\s+tokens",
        error_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _parse_provider_fallbacks(value: Any) -> list[dict[str, Any]]:
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        value = json.loads(value)
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise TypeError(
            "tau2_provider_fallbacks must be a dict, list of dicts, or JSON string"
        )
    providers: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise TypeError("Each tau2_provider_fallbacks entry must be a dict")
        providers.append(dict(item))
    return providers


def _provider_call_config(
    *,
    base_model: str,
    base_kwargs: dict[str, Any],
    provider: dict[str, Any],
    index: int,
) -> tuple[str, dict[str, Any], str]:
    provider = dict(provider)
    name = str(provider.pop("name", "") or f"fallback_{index}")
    call_model = str(provider.pop("model", base_model))
    if "base_url" in provider and "api_base" not in provider:
        provider["api_base"] = provider.pop("base_url")

    call_kwargs = dict(base_kwargs)
    call_kwargs.update(provider)
    return call_model, call_kwargs, name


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
    tau2_max_input_tokens = kwargs.pop("tau2_max_input_tokens", None)
    tau2_trim_content_chars = int(kwargs.pop("tau2_trim_content_chars", 8000))
    tau2_trim_tool_chars = int(kwargs.pop("tau2_trim_tool_chars", 4000))
    tau2_context_retry_margin = int(kwargs.pop("tau2_context_retry_margin", 4096))
    tau2_provider_fallbacks = _parse_provider_fallbacks(
        kwargs.pop("tau2_provider_fallbacks", None)
    )
    tau2_provider_fallback_sleep_seconds = float(
        kwargs.pop("tau2_provider_fallback_sleep_seconds", 0.5)
    )
    messages = _strip_thinking_from_messages(messages)
    kwargs.pop("tau2_empty_response_retries", None)
    kwargs.pop("tau2_empty_response_retry_sleep_seconds", None)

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
    effective_messages = messages
    if tau2_max_input_tokens is not None:
        effective_messages, trim_stats = _trim_messages_to_context_budget(
            messages,
            max_input_tokens=int(tau2_max_input_tokens),
            max_content_chars=tau2_trim_content_chars,
            max_tool_chars=tau2_trim_tool_chars,
        )
        if trim_stats["trimmed"]:
            logger.warning(
                "Trimmed prompt history for %s: est_tokens %s -> %s "
                "(dropped_segments=%s, budget=%s)",
                model,
                trim_stats["estimated_tokens_before"],
                trim_stats["estimated_tokens_after"],
                trim_stats["dropped_segments"],
                tau2_max_input_tokens,
            )
    litellm_messages = to_litellm_messages(effective_messages)
    tools = [tool.openai_schema for tool in tools] if tools else None
    if tools and tool_choice is None:
        tool_choice = "auto"

    providers = [{"name": "primary"}] + tau2_provider_fallbacks

    def call_completion_with_provider_fallback(
        litellm_messages_for_call: list[dict],
    ) -> ModelResponse:
        last_error: Exception | None = None
        for provider_index, provider in enumerate(providers):
            call_model, call_kwargs, provider_name = _provider_call_config(
                base_model=model,
                base_kwargs=kwargs,
                provider=provider,
                index=provider_index,
            )
            try:
                response = completion(
                    model=call_model,
                    messages=litellm_messages_for_call,
                    tools=tools,
                    tool_choice=tool_choice,
                    **call_kwargs,
                )
                if provider_index > 0:
                    logger.warning(
                        "LLM provider fallback succeeded for {} with provider={} model={}",
                        model,
                        provider_name,
                        call_model,
                    )
                return response
            except Exception as exc:
                if _extract_context_window(str(exc)) is not None:
                    raise
                last_error = exc
                if provider_index == len(providers) - 1:
                    raise
                next_provider = providers[provider_index + 1]
                next_name = str(
                    next_provider.get("name") or f"fallback_{provider_index + 1}"
                )
                logger.warning(
                    "LLM provider failed for {} provider={} model={}; switching to {}. error={}: {}",
                    model,
                    provider_name,
                    call_model,
                    next_name,
                    type(exc).__name__,
                    exc,
                )
                if tau2_provider_fallback_sleep_seconds > 0:
                    time.sleep(tau2_provider_fallback_sleep_seconds)

        assert last_error is not None
        raise last_error

    try:
        try:
            response = call_completion_with_provider_fallback(litellm_messages)
        except Exception as first_exc:
            context_window = _extract_context_window(str(first_exc))
            if context_window is None or tau2_max_input_tokens is None:
                raise
            retry_budget = max(1024, context_window[0] - tau2_context_retry_margin)
            retry_messages, retry_stats = _trim_messages_to_context_budget(
                messages,
                max_input_tokens=retry_budget,
                max_content_chars=max(512, tau2_trim_content_chars // 2),
                max_tool_chars=max(512, tau2_trim_tool_chars // 2),
            )
            logger.warning(
                "Retrying %s after context overflow: requested=%s limit=%s "
                "retry_budget=%s est_tokens %s -> %s dropped_segments=%s",
                model,
                context_window[1],
                context_window[0],
                retry_budget,
                retry_stats["estimated_tokens_before"],
                retry_stats["estimated_tokens_after"],
                retry_stats["dropped_segments"],
            )
            response = call_completion_with_provider_fallback(
                to_litellm_messages(retry_messages)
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
    content = _strip_thinking_content(response.message.content)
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
        raw_data=_strip_thinking_from_raw_data(response.to_dict()),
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


import re
import json
import logging
import ast
from typing import Optional, Tuple

# 假设 ToolCall, _safe_json_loads_recursive, logger 已经在你的上下文中定义
# 此处仅展示核心修改后的 parse 函数

def parse_tool_calls_from_content(content: str) -> Tuple[str, Optional[list[ToolCall]]]:
    """
    Parse tool calls from content and return the remaining text content.

    Args:
        content: The content string that may contain tool calls

    Returns:
        A tuple containing:
        1. The text content (content with tool calls removed/stripped).
        2. List of ToolCall objects if found, None otherwise.
    """
    if not content:
        return "", None

    text = content.strip()

    # ------- Case 1: XML 格式 (<tool_call>...</tool_call>) -------
    pattern = r'<tool_call>\s*(.*?)\s*</tool_call>'
    matches = re.findall(pattern, text, re.DOTALL | re.IGNORECASE)

    if matches:
        tool_calls: list[ToolCall] = []
        for i, match in enumerate(matches):
            inner = match.strip()
            # 递归 JSON 解析
            tool_data = _safe_json_loads_recursive(inner)
            
            # 统一转为 list[dict] 处理
            if isinstance(tool_data, dict):
                objs = [tool_data]
            elif isinstance(tool_data, list):
                objs = tool_data
            else:
                continue # 解析失败跳过

            for obj in objs:
                if not isinstance(obj, dict):
                    continue
                if "name" not in obj:
                    logger.warning(f"Tool call missing 'name' field: {str(obj)[:100]}")
                    continue

                arguments = obj.get("arguments", {})
                
                # 处理 arguments 可能是字符串的情况
                if isinstance(arguments, str):
                    args_obj = _safe_json_loads_recursive(arguments)
                    if args_obj is None:
                        try:
                            args_obj = ast.literal_eval(arguments)
                        except Exception:
                            pass
                    if isinstance(args_obj, dict):
                        arguments = args_obj

                tool_call = ToolCall(
                    id=obj.get("id") or f"call_{i}_{abs(hash(match)) % 100000}",
                    name=obj["name"],
                    arguments=arguments,
                )
                tool_calls.append(tool_call)

        if tool_calls:
            # 关键修改：将匹配到的 <tool_call>... 部分替换为空，得到纯文本内容
            text_content = re.sub(pattern, "", text, flags=re.DOTALL | re.IGNORECASE).strip()
            return text_content, tool_calls

    # ------- Case 2: 纯 JSON / JSON 字符串 -------
    # 如果 XML 没匹配到，或者匹配了但没解析出有效工具，尝试作为纯 JSON 处理
    obj = _safe_json_loads_recursive(text)
    
    if obj is not None:
        tool_calls: list[ToolCall] = []

        # 统一成 list 处理
        if isinstance(obj, dict):
            objs = [obj]
        elif isinstance(obj, list):
            objs = obj
        else:
            # 解析出来的既不是 dict 也不是 list，说明可能只是普通文本（虽然被误判为 JSON 基础类型），原样返回
            return text, None

        valid_json_tools = False
        for i, o in enumerate(objs):
            if not isinstance(o, dict):
                continue
            
            # 只有当含有 name 字段时，才认为是 ToolCall，否则可能是普通 JSON 数据
            name = o.get("name")
            if not name:
                continue
            
            valid_json_tools = True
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

        if valid_json_tools and tool_calls:
            # 如果全是 JSON 结构且成功解析为工具，说明没有“文本思考”，文本返回空字符串
            return "", tool_calls

    # ------- Case 3: 既没有 XML 也没有解析出 JSON 工具 -------
    # 将原始内容作为文本返回，工具列表为 None
    return text, None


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
    
    content = _strip_thinking_content(message_data.get("content"))
    tool_calls = None
    original_content = content  # Keep original for raw_data
    
    # ----------------------------------------------------------------------
    # 1. Initialize variables
    # ----------------------------------------------------------------------
    reasoning_content = None  # 用于存储 <think> 内部的内容
    
    # ----------------------------------------------------------------------
    # 2. Parse <think> and <tool_call> from content
    # ----------------------------------------------------------------------
    if content:
        # Pattern to match <tool_call>...</tool_call> content
        tool_call_pattern = r'<tool_call>(.*?)</tool_call>'
        # [新增] Pattern to match <message>...</message> content
        message_pattern = r'<message>(.*?)</message>'
        
        # --- [新增] Extract Message Content ---
        # 如果存在 <message> 标签，则提取其中的内容作为最终的 content
        message_match = re.search(message_pattern, content, re.DOTALL)
        if message_match:
            content = message_match.group(1).strip()
        
        # --- Extract Tool Calls ---
        # Find all tool_call blocks (in case there are multiple)
        tool_call_matches = re.finditer(tool_call_pattern, content, re.DOTALL)
        parsed_tool_calls_from_tags = []
        
        for match in tool_call_matches:
            json_str = match.group(1).strip()
            try:
                # Parse the JSON string: {"name": "func", "arguments": {...}}
                tool_payload = json.loads(json_str)
                
                # Construct ToolCall object
                # Note: Adjust fields based on your actual ToolCall class definition
                parsed_tool_calls_from_tags.append(
                    ToolCall(
                        id="",  # ID usually not provided in this format, leave empty or generate UUID
                        name=tool_payload.get("name"),
                        arguments=tool_payload.get("arguments", {})
                    )
                )
            except json.JSONDecodeError as e:
                logger.error(f"Failed to decode JSON from tool_call tag: {e}")
            except Exception as e:
                logger.error(f"Error creating ToolCall object: {e}")

        if parsed_tool_calls_from_tags:
            # If tool calls were found in tags, remove them from visible content
            content = re.sub(tool_call_pattern, '', content, flags=re.DOTALL).strip()
            
            # If standard tool_calls list is empty, initialize it
            if tool_calls is None:
                tool_calls = []
            tool_calls.extend(parsed_tool_calls_from_tags)

    # ----------------------------------------------------------------------
    # 3. Handle Standard Tool Calls (Native API)
    # ----------------------------------------------------------------------
    # Keep this logic to support native tool calling if the model returns it in message_data
    if message_data.get("tool_calls") and not tool_calls:
        tool_calls = [
            ToolCall(
                id=tc.get("id", ""),
                name=tc["function"]["name"],
                arguments=json.loads(tc["function"]["arguments"]),
            )
            for tc in message_data["tool_calls"]
        ]

    # ----------------------------------------------------------------------
    # 4. Finalize Content
    # ----------------------------------------------------------------------
    # If content is empty after stripping tags (meaning the message was purely thought+tool),
    # set it to None so the system knows it's a function call message, not a text message.
    if not content and tool_calls:
        content = None

    # ----------------------------------------------------------------------
    # 5. Prepare raw_data
    # ----------------------------------------------------------------------
    raw_data = _strip_thinking_from_raw_data(dict(choice_data))

    # ----------------------------------------------------------------------
    # 6. Construct Message
    # ----------------------------------------------------------------------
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
