"""
VLLM client wrapper for local model inference.
Provides a litellm-compatible interface for vLLM models.
"""
from typing import Any, Optional

import requests
from loguru import logger

from tau2.config import (
    LOCAL_MODEL_PATHS,
    VLLM_API_BASE_AGENT,
    VLLM_API_BASE_USER,
    VLLM_MODEL_NAMES,
    VLLM_TIMEOUT,
)
import os


class VLLMClient:
    """
    Client for vLLM OpenAI-compatible API.
    Provides a litellm-compatible interface.
    """

    def __init__(self, model_name: str, role: Optional[str] = "agent", api_base: Optional[str] = None):
        """
        Initialize the VLLM client.

        Args:
            model_name: The model name (e.g., 'qwen-2.5-32b')
            api_base: The vLLM API base URL. If None, uses default from config.
        """
        self.model_name = model_name
        if role == "user":
            env_api_base = os.getenv("VLLM_API_BASE_USER")
            self.api_base = env_api_base if env_api_base else VLLM_API_BASE_USER
        else:
            env_api_base = os.getenv("VLLM_API_BASE_AGENT")
            self.api_base = env_api_base if env_api_base else VLLM_API_BASE_AGENT
        logger.info(f"Using vLLM API base URL: {self.api_base}")
        
        self.model_path = LOCAL_MODEL_PATHS.get(model_name)
        if self.model_path is None:
            raise ValueError(
                f"Model '{model_name}' not found in LOCAL_MODEL_PATHS. "
                f"Available models: {list(LOCAL_MODEL_PATHS.keys())}"
            )
        # Get the model identifier to use in API requests
        # If VLLM_MODEL_NAMES specifies a name, use it; otherwise use model path
        self.vllm_model_id = VLLM_MODEL_NAMES.get(model_name)
        if self.vllm_model_id is None:
            self.vllm_model_id = self.model_path
        logger.info(
            f"Initialized VLLM client for model '{model_name}' at {self.model_path}, "
            f"using identifier '{self.vllm_model_id}'"
        )

    def completion(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        tool_choice: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> dict:
        """
        Generate a completion using vLLM.
        """
        payload = {
            "model": self.vllm_model_id,
            "messages": messages,
            "temperature": temperature,
        }

        if tools is not None:
            payload["tools"] = tools
            if tool_choice is not None:
                if tool_choice in ["auto", "none", "required"]:
                    payload["tool_choice"] = tool_choice
                else:
                    logger.warning(
                        f"tool_choice '{tool_choice}' may not be supported by vLLM, "
                        f"omitting tool_choice parameter"
                    )

        if max_tokens is not None:
            MAX_TOKENS_LIMIT = 30000
            if max_tokens > MAX_TOKENS_LIMIT:
                logger.warning(
                    f"max_tokens ({max_tokens}) exceeds limit ({MAX_TOKENS_LIMIT}), "
                    f"capping to {MAX_TOKENS_LIMIT}"
                )
                payload["max_tokens"] = MAX_TOKENS_LIMIT
            else:
                payload["max_tokens"] = max_tokens

        unsupported_params = [
            "num_retries",
            "thinking",
            "seed",
        ]
        for key, value in kwargs.items():
            if key not in unsupported_params:
                payload[key] = value

        url = f"{self.api_base}/chat/completions"
        last_error: Optional[Exception] = None
        max_retries = 5

        for attempt in range(1, max_retries + 1):
            try:
                response = requests.post(
                    url,
                    json=payload,
                    timeout=VLLM_TIMEOUT,
                )
                response.raise_for_status()
                result = response.json()
                result["model"] = self.model_name
                return result

            except requests.exceptions.HTTPError as e:
                last_error = e
                error_details = ""
                try:
                    error_response = response.json()
                    if "error" in error_response:
                        error_details = f"Error: {error_response['error']}"
                    else:
                        error_details = f"Response: {error_response}"
                except Exception:
                    error_details = f"Response text: {response.text[:500]}"

                # ---- 这里是关键修改：专门处理 max_tokens / 长度超限 的 400 错误 ----
                if response.status_code == 400:
                    error_text = str(error_details).lower()

                    # 你可以按实际 vLLM 的报错信息再加几个关键词
                    is_max_token_error = any(
                        kw in error_text
                        for kw in [
                            "max_tokens",
                            "max new tokens",
                            "too many tokens",
                            "context length",
                            "exceeds the maximum"  # 常见提示
                        ]
                    )

                    if is_max_token_error:
                        logger.warning(
                            "vLLM returned 400 due to max_tokens/context length, "
                            "returning empty completion instead of raising."
                        )
                        import time
                        now = int(time.time())
                        # 构造一个 litellm / OpenAI 兼容的“空消息”响应
                        return {
                            "id": f"vllm-max-tokens-{now}",
                            "object": "chat.completion",
                            "created": now,
                            "model": self.model_name,
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {
                                        "role": "assistant",
                                        "content": "###STOP###",
                                    },
                                    # 你也可以改成 "error" 之类，看你上游怎么处理
                                    "finish_reason": "length",
                                }
                            ],
                            # usage 可以随便填一个安全的默认值，避免上游依赖时报错
                            "usage": {
                                "prompt_tokens": 0,
                                "completion_tokens": 0,
                                "total_tokens": 0,
                            },
                        }

                    # 其他 400 逻辑照旧
                    if "tool_choice" in error_text or "tool-call" in error_text:
                        logger.warning(
                            "vLLM server doesn't support tool_choice parameter. "
                            "Retrying without tool_choice (tools will be in text format)."
                        )
                        payload.pop("tool_choice", None)
                        continue

                    error_msg = (
                        f"Bad Request (400) from vLLM server. {error_details}\n"
                        f"Request payload: model={self.vllm_model_id}, "
                        f"temperature={temperature}, max_tokens={max_tokens}, "
                        f"has_tools={tools is not None}, tool_choice={tool_choice}\n"
                        f"Common causes:\n"
                        f"1. max_tokens too large (vLLM may have limits)\n"
                        f"2. Unsupported parameters in request\n"
                        f"3. Tool format incompatible with vLLM version\n"
                        f"4. vLLM server needs --enable-auto-tool-choice for tool_choice"
                    )
                    logger.error(error_msg)
                    logger.debug(f"Full payload: {payload}")
                    if attempt == max_retries:
                        raise ValueError(error_msg) from e
                    continue

                elif response.status_code == 404:
                    error_msg = (
                        f"Model '{self.vllm_model_id}' not found on vLLM server. "
                        f"Please check:\n"
                        f"1. vLLM server is running at {self.api_base}\n"
                        f"2. Model path matches the one used when starting vLLM server\n"
                        f"3. If vLLM server was started with --served-model-name, "
                        f"set VLLM_MODEL_NAMES['{self.model_name}'] to that name in config.py\n"
                        f"{error_details}"
                    )
                    logger.error(error_msg)
                    if attempt == max_retries:
                        raise ValueError(error_msg) from e
                    continue
                else:
                    error_msg = (
                        f"VLLM API request failed with status {response.status_code}: {e}\n"
                        f"{error_details}"
                    )
                    logger.error(error_msg)
                    if attempt == max_retries:
                        raise e
                    continue

            except requests.exceptions.RequestException as e:
                last_error = e
                error_msg = (
                    f"Failed to connect to vLLM server at {self.api_base}. "
                    f"Please ensure vLLM server is running."
                )
                logger.error(error_msg)
                if attempt == max_retries:
                    raise ConnectionError(error_msg) from e
                continue

        if last_error is not None:
            raise last_error

        raise RuntimeError("Unexpected error: vLLM request retries exhausted without exception")
def is_local_model(model_name: str) -> bool:
    """
    Check if a model name corresponds to a local vLLM model.

    Args:
        model_name: The model name to check

    Returns:
        True if the model is a local model, False otherwise
    """
    return model_name in LOCAL_MODEL_PATHS

