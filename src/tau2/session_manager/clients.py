from abc import ABC, abstractmethod
from typing import Any, Optional

import requests

from utils.client.openai_client import generate_with_openai
from utils.client.vllm_client import generate_chat_with_vllm


class AgentClient(ABC):
    @abstractmethod
    def generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> dict[str, Any]:
        raise NotImplementedError

    @property
    @abstractmethod
    def model_id(self) -> str:
        raise NotImplementedError


class VllmAgentClient(AgentClient):
    def __init__(
        self,
        api_base: str,
        model_id: Optional[str] = None,
        timeout_seconds: int = 120,
    ):
        self.api_base = api_base.rstrip("/")
        if not self.api_base.endswith("/v1"):
            self.api_base = f"{self.api_base}/v1"
        self.timeout_seconds = timeout_seconds
        self._model_id = model_id or self._resolve_model_id()

    @property
    def model_id(self) -> str:
        return self._model_id

    def _resolve_model_id(self) -> str:
        response = requests.get(
            f"{self.api_base}/models",
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data", [])
        if not data:
            raise RuntimeError(f"No model found from {self.api_base}/models")
        model_id = data[0].get("id")
        if not model_id:
            raise RuntimeError(f"Invalid /models response from {self.api_base}/models")
        return model_id

    def generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> dict[str, Any]:
        result = generate_chat_with_vllm(
            messages=messages,
            api_base=self.api_base,
            model_id=self._model_id,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=self.timeout_seconds,
        )
        return {
            "model": self._model_id,
            "content": result.get("content", "") or "",
            "usage": result.get("usage"),
            "raw_data": result.get("raw_data"),
        }


class OpenAIAgentClient(AgentClient):
    def __init__(
        self,
        model_id: str,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
    ):
        if not model_id:
            raise ValueError("OpenAI backend requires non-empty model_id.")
        self._model_id = model_id
        self.api_base = api_base
        self.api_key = api_key

    @property
    def model_id(self) -> str:
        return self._model_id

    def generate(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> dict[str, Any]:
        result = generate_with_openai(
            model=self._model_id,
            messages=messages,
            api_base=self.api_base,
            api_key=self.api_key,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return {
            "model": self._model_id,
            "content": result.get("content", "") or "",
            "usage": result.get("usage"),
            "raw_data": result.get("raw_data"),
        }

