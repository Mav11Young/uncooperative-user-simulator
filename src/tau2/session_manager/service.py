import asyncio
import concurrent.futures
import copy
import json
import os
import re
import uuid
import fcntl
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Optional, Union
import ast
import threading

import requests
import uvicorn
from fastapi import FastAPI, HTTPException
from loguru import logger
from pydantic import BaseModel, Field

from src.tau2.user.sft_stack_user_simulator_v0.user_simulator import (
    SftStackUserSimulatorV0,
    _get_tool_definitions_json,
    parse_llm_output,
)
from tau2.data_model.message import AssistantMessage, ToolMessage, UserMessage
from tau2.data_model.simulation import SimulationRun, TerminationReason
from tau2.data_model.tasks import Task
from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation
from tau2.run import load_tasks
from tau2.utils.utils import DATA_DIR
from user_simulator.stack_evaluator.distilled.prompts import (
    build_nlg_consistency_evaluator_prompt,
    build_stack_logic_evaluator_prompt,
)
from src.tau2.session_manager.tau_runtime import (
    TauBenchAgentRuntime,
    build_agent_runtime,
    run_agent_until_user_visible_message,
    setup_agent_backend_env,
)


class SessionStatus(str, Enum):
    INIT = "INIT"
    AGENT_PROCESSING = "AGENT_PROCESSING"
    WAIT_TASK_A = "WAIT_TASK_A"
    WAIT_TASK_B = "WAIT_TASK_B"
    COMPLETED = "COMPLETED"
    ERROR = "ERROR"


STATUS_DESC = {
    SessionStatus.INIT: "Session created and initializing task context.",
    SessionStatus.AGENT_PROCESSING: "Waiting for internal agent inference.",
    SessionStatus.WAIT_TASK_A: "Agent response ready, waiting for stack operations.",
    SessionStatus.WAIT_TASK_B: "Stack updated, waiting for natural language response.",
    SessionStatus.COMPLETED: "Session finished.",
    SessionStatus.ERROR: "Session failed due to internal error.",
}


class SessionCreateRequest(BaseModel):
    domain: str
    task_id: str
    trial: int = 0
    run_id: str = Field(
        ...,
        description="Target run id from POST /run/new. No default run; create a run before sessions.",
    )
    exp_name: Optional[str] = Field(
        default=None,
        description="Optional experiment name segment for data/session_client/{exp_name}/...",
    )
    session_id: Optional[str] = Field(
        default=None,
        description=(
            "Optional session directory id; must be unique among active sessions. "
            "If omitted, auto session_{idx+1} under current exp/run (disk + in-memory)."
        ),
    )


class SessionCreateResponse(BaseModel):
    session_id: str


class RunNewRequest(BaseModel):
    exp_name: Optional[str] = Field(
        default=None,
        description="If set, updates the active experiment name for subsequent sessions.",
    )
    run_name: Optional[str] = Field(
        default=None,
        description=(
            "Optional run directory name under exp. If omitted, "
            "next run_{max+1} where max is from existing run_<digits> dirs."
        ),
    )


class RunNewResponse(BaseModel):
    run_id: str
    run_name: str
    exp_name: str


class RunStopRequest(BaseModel):
    exp_name: Optional[str] = Field(
        default=None,
        description="Experiment segment; defaults to manager SESSION_EXP_NAME.",
    )
    run_id: Optional[str] = Field(
        default=None,
        description=(
            "Run to stop and remove from memory. If omitted, picks last run under exp_name "
            "(max run_<n> among active runs, else latest created_at)."
        ),
    )


class RunStopResponse(BaseModel):
    stopped_run_id: str
    run_name: str
    exp_name: str
    cancelled_sessions: int


class SessionStatusResponse(BaseModel):
    session_id: str
    status: SessionStatus
    description: str
    step: int
    done: bool
    error: Optional[str] = None


class PromptResponse(BaseModel):
    session_id: str
    status: SessionStatus
    prompt: list[dict[str, str]]


class StackActionRequest(BaseModel):
    num_rollouts: int = 1
    inputs: Optional[list[str]] = None
    think_lengths: Optional[list[Optional[int]]] = None
    stack_ops_text: Optional[str] = None


class NlgActionRequest(BaseModel):
    num_rollouts: int = 1
    inputs: Optional[list[str]] = None
    think_lengths: Optional[list[Optional[int]]] = None
    nlg_text: Optional[str] = None


class StackActionResponse(BaseModel):
    scores: list[float]
    selected_index: int
    is_done: bool
    current_status: SessionStatus


class NlgActionResponse(BaseModel):
    scores: list[float]
    selected_index: int
    is_done: bool
    current_status: SessionStatus


class SessionRecord:
    def __init__(
        self,
        session_id: str,
        domain: str,
        task_set_name: str,
        task_split_name: Optional[str],
        task: Task,
        trial: int,
        runtime: TauBenchAgentRuntime,
        simulator: SftStackUserSimulatorV0,
        max_turns: int,
        run_id: str,
        run_name: str,
        exp_name: str,
    ):
        self.session_id = session_id
        self.run_id = run_id
        self.run_name = run_name
        self.exp_name = exp_name
        self.client_data_events: list[dict[str, Any]] = []
        self.domain = domain
        self.task_set_name = task_set_name
        self.task_split_name = task_split_name
        self.task = task
        self.trial = trial
        self.runtime = runtime
        self.simulator = simulator
        self.state = simulator.get_init_state(message_history=None)
        self.status = SessionStatus.INIT
        self.error: Optional[str] = None
        self.created_at = _now_iso()
        self.updated_at = self.created_at
        self.ended_at: Optional[str] = None
        self.max_turns = max_turns
        self.step = 0
        self.stack_logs: list[dict[str, Any]] = []
        self.status_trace: list[dict[str, Any]] = []
        self.reward_a_history: list[dict[str, Any]] = []
        self.reward_b_history: list[dict[str, Any]] = []
        self.stage1_context: dict[str, Any] = {}
        self.done = False
        self.stop_reason: Optional[str] = None
        self.simulation_saved = False
        self.agent_calls: list[dict[str, Any]] = []
        self.task_reward: Optional[float] = None
        self.task_reward_info: Optional[dict[str, Any]] = None
        self.task_reward_error: Optional[str] = None
        self.lock = asyncio.Lock()
        self.agent_task: Optional[asyncio.Task] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_path_segment(name: str) -> str:
    t = name.strip().replace("/", "_").replace("\\", "_").replace("..", "_")
    return t or "default"


_RUN_NAME_NUMERIC = re.compile(r"^run_(\d+)$")
_SESSION_ID_NUMERIC = re.compile(r"^session_(\d+)$")


def _next_run_name_from_exp_dir(
    exp_dir: Path, active_run_names: Iterable[str] = ()
) -> str:
    """Next run_<n> under exp_dir.

    Uses the max index among (1) existing child dirs named run_<digits> on disk and
    (2) in-process active run names for the same experiment. Without (2), consecutive
    POST /run/new calls could all pick run_1 before the first session flushes and
    creates the directory.
    """
    max_idx = 0
    try:
        if exp_dir.is_dir():
            for p in exp_dir.iterdir():
                if p.is_dir():
                    m = _RUN_NAME_NUMERIC.match(p.name)
                    if m:
                        max_idx = max(max_idx, int(m.group(1)))
    except OSError as exc:
        logger.warning(f"Could not scan exp dir for run_*: {exp_dir}: {exc}")
    for name in active_run_names:
        m = _RUN_NAME_NUMERIC.match(name)
        if m:
            max_idx = max(max_idx, int(m.group(1)))
    return f"run_{max_idx + 1}"


def _max_session_numeric_index(
    run_dir: Path,
    session_keys: set[str],
) -> int:
    max_idx = 0
    try:
        if run_dir.is_dir():
            for p in run_dir.iterdir():
                if p.is_dir():
                    m = _SESSION_ID_NUMERIC.match(p.name)
                    if m:
                        max_idx = max(max_idx, int(m.group(1)))
    except OSError as exc:
        logger.warning(f"Could not scan run dir for session_*: {run_dir}: {exc}")
    for k in session_keys:
        m = _SESSION_ID_NUMERIC.match(k)
        if m:
            max_idx = max(max_idx, int(m.group(1)))
    return max_idx


class _SessionPlaceholder:
    """Reserved slot while create_session builds SessionRecord (avoids duplicate auto ids)."""

    __slots__ = ()


SESSION_ID_PLACEHOLDER = _SessionPlaceholder()


class RunState:
    """One logical run: owns sessions under session_client/<exp>/<run_name>/."""

    def __init__(self, run_id: str, run_name: str, exp_name: str) -> None:
        self.run_id = run_id
        self.run_name = run_name
        self.exp_name = exp_name
        self.sessions: dict[str, Union[SessionRecord, _SessionPlaceholder]] = {}
        self.created_at = _now_iso()


def _strip_think_blocks(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(
        r"<(?:redacted_reasoning|think)>.*?</(?:redacted_reasoning|think)>",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return cleaned.strip()


THINK_PATTERN = re.compile(
    r"<(?:redacted_reasoning|think)>(.*?)</(?:redacted_reasoning|think)>",
    re.IGNORECASE | re.DOTALL,
)
DEFAULT_THINK_LENGTH_ALPHA = 5e-4
DEFAULT_THINK_TOKENIZER_PATH = os.environ.get(
    "THINK_TOKENIZER_PATH",
    os.path.join(os.environ.get("HF_MODELS_DIR", ""), "Qwen", "Qwen3-8B"),
)


def _extract_think_content(text: str) -> str:
    if not text:
        return ""
    match = THINK_PATTERN.search(text)
    if not match:
        return ""
    return match.group(1).strip()


def _has_think_block(text: str) -> bool:
    return bool(THINK_PATTERN.search(text or ""))


def _normalize_rollout_inputs(
    inputs: Optional[list[str]],
    legacy_text: Optional[str],
) -> list[str]:
    if inputs is not None:
        normalized = [str(x) for x in inputs]
    elif legacy_text is not None:
        normalized = [legacy_text]
    else:
        normalized = []
    return normalized


def _select_best_index(scores: list[float]) -> int:
    if not scores:
        return 0
    best_idx, best_score = 0, scores[0]
    for idx, score in enumerate(scores[1:], start=1):
        if score > best_score:
            best_idx = idx
            best_score = score
    return best_idx


def _safe_json_list_from_stack_view(stack_view: str) -> list[dict[str, Any]]:
    if not stack_view:
        return []
    if stack_view.startswith("[]"):
        return []
    try:
        parsed = json.loads(stack_view)
        if isinstance(parsed, list):
            return parsed
    except Exception:
        logger.warning(f"Failed to parse stack view: {stack_view[:200]}")
    return []


def _message_to_chatml(message: Any) -> Optional[dict[str, str]]:
    role = getattr(message, "role", None)
    content = getattr(message, "content", None)
    if role not in {"system", "assistant", "user"}:
        return None
    if not content:
        return None
    return {"role": role, "content": content}


def _format_conversation_history(messages: list[Any], up_to_index: int) -> str:
    lines: list[str] = []
    for msg in messages[:up_to_index]:
        role = getattr(msg, "role", "")
        content = getattr(msg, "content", "") or ""
        if role not in {"assistant", "user"}:
            continue
        if not content:
            continue
        lines.append(f"{role.capitalize()}: {content}")
    return "\n".join(lines) if lines else "No prior conversation."


def _extract_latest_agent_and_history(messages: list[Any]) -> tuple[str, str]:
    last_agent_message = ""
    last_agent_index = -1
    for i in range(len(messages) - 1, -1, -1):
        if getattr(messages[i], "role", "") == "assistant":
            last_agent_message = getattr(messages[i], "content", "") or ""
            last_agent_index = i
            break
    history_cut = last_agent_index if last_agent_index >= 0 else len(messages)
    history = _format_conversation_history(messages, history_cut)
    return last_agent_message, history


def _extract_score_dict(details: dict[str, Any]) -> dict[str, float]:
    dim_scores = details.get("dimension_scores", {})
    if not isinstance(dim_scores, dict):
        dim_scores = {}
    reward: dict[str, float] = {}
    for name, value in dim_scores.items():
        if isinstance(value, (int, float)):
            reward[name] = float(value)
        elif isinstance(value, dict):
            for key in ("score", "pass", "value"):
                if isinstance(value.get(key), (int, float, bool)):
                    reward[name] = float(value.get(key))
                    break
    # Some evaluator outputs put dimensions at top level instead of dimension_scores.
    if not reward:
        for key in ("soundness", "faithfulness", "adherence"):
            v = details.get(key)
            if isinstance(v, (int, float, bool)):
                reward[key] = float(v)
    if not reward and isinstance(details.get("overall_pass"), bool):
        reward["overall_pass"] = float(details["overall_pass"])
    return reward


def _stack_rollout_format_valid(rollout_text: str) -> bool:
    """Think block and/or parseable tool_call JSON both count as valid stack rollout format."""
    if _has_think_block(rollout_text):
        return True
    _, tool_content = parse_llm_output(rollout_text, "tool_call")
    return bool((tool_content or "").strip())


def _aggregate_scalar_reward(reward_dict: dict[str, Any]) -> float:
    values = [float(v) for v in reward_dict.values() if isinstance(v, (int, float, bool))]
    if not values:
        return 0.0
    return sum(values) / len(values)


def _contains_stop_token(text: str) -> bool:
    if not text:
        return False
    patterns = [
        r"###\s*STOP\s*###",
        r"<\s*STOP\s*>",
        r"\bSTOP\b",
    ]
    return any(re.search(p, text, flags=re.IGNORECASE) for p in patterns)


def _strip_stop_token(text: str) -> str:
    """Remove STOP token from text. Align with SftStackUserSimulatorV0 when stack not empty."""
    if not text:
        return text
    # Same patterns as _contains_stop_token, strip in order
    text = re.sub(r"###\s*STOP\s*###", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<\s*STOP\s*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bSTOP\b", "", text, flags=re.IGNORECASE)
    return text.strip()


def _resolve_task_scope(domain: str) -> tuple[str, Optional[str]]:
    """
    Parse user-facing domain identifiers.

    Supports:
    - raw task-set name: retail_train_new
    - alias style: Base-retail_train_new-train
    """
    normalized = domain.strip()
    if normalized.startswith("Base-"):
        parts = normalized.split("-")
        if len(parts) >= 3:
            task_split_name = parts[-1]
            task_set_name = "-".join(parts[1:-1])
            return task_set_name, task_split_name
    return normalized, None


def _message_to_record_dict(message: Any, turn_idx: int) -> dict[str, Any]:
    if hasattr(message, "model_dump"):
        record = message.model_dump()
    else:
        record = {
            "role": getattr(message, "role", None),
            "content": getattr(message, "content", None),
        }
    record["turn_idx"] = turn_idx
    return record


class SessionManager:
    def __init__(
        self,
        agent_backend: str,
        agent_implementation: str,
        agent_vllm_url: str,
        agent_llm: str,
        agent_llm_args: dict[str, Any],
        agent_openai_base_url: Optional[str],
        agent_openai_api_key: Optional[str],
        evaluator_vllm_url: str,
        debug_mode: bool = False,
        agent_model_id: Optional[str] = None,
        evaluator_model_id: Optional[str] = None,
        max_turns: int = 40,
        timeout_seconds: int = 120,
        save_root: Optional[Path] = None,
        main_task_name: str = "session_manager",
        simulation_file_name: str = "simulation.json",
        stack_ops_strict: bool = False,
        think_length_alpha: float = DEFAULT_THINK_LENGTH_ALPHA,
        think_tokenizer_path: str = DEFAULT_THINK_TOKENIZER_PATH,
    ):
        self.agent_backend = agent_backend.lower().strip()
        self.agent_implementation = agent_implementation
        self.agent_vllm_url = self._normalize_vllm_url(agent_vllm_url)
        self.agent_llm = agent_llm
        self.agent_llm_args = agent_llm_args
        self.agent_openai_base_url = agent_openai_base_url
        self.agent_openai_api_key = agent_openai_api_key
        self.evaluator_vllm_url = self._normalize_vllm_url(evaluator_vllm_url)
        self.agent_model_id = agent_model_id
        self.evaluator_model_id = evaluator_model_id
        self.debug_mode = debug_mode
        self.max_turns = max_turns
        self.timeout_seconds = timeout_seconds
        self.stack_ops_strict = stack_ops_strict
        self.think_length_alpha = think_length_alpha
        self.think_tokenizer_path = think_tokenizer_path
        self.save_root = save_root or (DATA_DIR / "simulations")
        self.main_task_name = main_task_name.strip() or "session_manager"
        self.simulation_file_name = simulation_file_name.strip() or "simulation.json"
        if not self.simulation_file_name.endswith(".json"):
            self.simulation_file_name = f"{self.simulation_file_name}.json"
        self.experiment_save_dir = self.save_root / self.main_task_name
        self.batch_save_path = self.experiment_save_dir / self.simulation_file_name
        self.experiment_save_dir.mkdir(parents=True, exist_ok=True)
        root_env = os.getenv("SESSION_CLIENT_DATA_ROOT")
        if root_env:
            self.session_client_root = Path(root_env).expanduser().resolve()
        else:
            self.session_client_root = (DATA_DIR / "session_client").resolve()
        self.exp_name = _safe_path_segment(os.getenv("SESSION_EXP_NAME", "default"))
        # Runs are created only via POST /run/new (no bootstrapped default run).
        self.runs: dict[str, RunState] = {}
        self._last_run_id = ""
        self.sessions_lock = asyncio.Lock()
        self.save_file_lock = asyncio.Lock()
        self._think_tokenizer = None
        self._think_tokenizer_lock = threading.Lock()
        self._io_thread_pool: Optional[concurrent.futures.ThreadPoolExecutor] = None

    @staticmethod
    def _normalize_vllm_url(base_url: str) -> str:
        url = base_url.strip().rstrip("/")
        if not url.endswith("/v1"):
            url = f"{url}/v1"
        return url

    async def startup(self) -> None:
        # Bounded pool for asyncio.to_thread / run_in_executor(None, ...). On Slurm or
        # when co-located with vLLM, the default executor can grow and hit RLIMIT_NPROC
        # ("can't start new thread"). Cap workers via SESSION_IO_THREAD_POOL_SIZE (default 8).
        pool_size = max(1, int(os.getenv("SESSION_IO_THREAD_POOL_SIZE", "8")))
        self._io_thread_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=pool_size,
            thread_name_prefix="sm_io",
        )
        asyncio.get_running_loop().set_default_executor(self._io_thread_pool)

        setup_agent_backend_env(
            backend=self.agent_backend,
            agent_vllm_url=self.agent_vllm_url,
            openai_api_base=self.agent_openai_base_url,
            openai_api_key=self.agent_openai_api_key,
        )
        # Keep backward compatibility with AGENT_MODEL_ID naming.
        self.agent_model_id = self.agent_model_id or self.agent_llm
        if not self.debug_mode:
            self.evaluator_model_id = self.evaluator_model_id or await self._resolve_model_id(
                self.evaluator_vllm_url
            )
        logger.info(
            f"SessionManager started. debug_mode={self.debug_mode}, "
            f"agent_backend={self.agent_backend}, agent_impl={self.agent_implementation}, "
            f"agent_model={self.agent_model_id}, "
            f"evaluator_model={self.evaluator_model_id}, save_root={self.save_root}, "
            f"main_task_name={self.main_task_name}, "
            f"simulation_file_name={self.simulation_file_name}, "
            f"batch_save_path={self.batch_save_path}, "
            f"stack_ops_strict={self.stack_ops_strict}, "
            f"think_length_alpha={self.think_length_alpha}, "
            f"think_tokenizer_path={self.think_tokenizer_path}, "
            f"active_runs={len(self.runs)}, last_run_id={self._last_run_id}, exp_name={self.exp_name}, "
            f"session_client_root={self.session_client_root}"
        )

    async def shutdown(self) -> None:
        if self._io_thread_pool is None:
            return
        pool = self._io_thread_pool
        self._io_thread_pool = None
        asyncio.get_running_loop().set_default_executor(None)
        # Sync shutdown: avoid asyncio.to_thread here (same pool / OS thread limits).
        pool.shutdown(wait=True)

    async def _resolve_model_id(self, api_base: str) -> str:
        url = f"{api_base}/models"
        payload = await asyncio.to_thread(self._sync_get_json, url)
        data = payload.get("data", [])
        if not data:
            raise RuntimeError(f"No model found from {url}")
        model_id = data[0].get("id")
        if not model_id:
            raise RuntimeError(f"Invalid /models response from {url}")
        return model_id

    async def _chat_completion(
        self,
        api_base: str,
        model: str,
        messages: list[dict[str, str]],
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> dict[str, Any]:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        return await asyncio.to_thread(
            self._sync_post_json,
            f"{api_base}/chat/completions",
            payload,
        )

    def _sync_get_json(self, url: str) -> dict[str, Any]:
        resp = requests.get(url, timeout=self.timeout_seconds)
        resp.raise_for_status()
        return resp.json()

    def _sync_post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = requests.post(url, json=payload, timeout=self.timeout_seconds)
        resp.raise_for_status()
        return resp.json()

    def _get_think_tokenizer(self):
        if self._think_tokenizer is not None:
            return self._think_tokenizer
        with self._think_tokenizer_lock:
            if self._think_tokenizer is None:
                from transformers import AutoTokenizer

                self._think_tokenizer = AutoTokenizer.from_pretrained(
                    self.think_tokenizer_path
                )
        return self._think_tokenizer

    def _calculate_think_length(self, text: str) -> int:
        think_content = _extract_think_content(text)
        if not think_content:
            return 0
        tokenizer = self._get_think_tokenizer()
        return len(tokenizer.encode(think_content))

    def _resolve_think_lengths(
        self,
        inputs: list[str],
        think_lengths: Optional[list[Optional[int]]],
    ) -> list[int]:
        resolved: list[int] = []
        for idx, text in enumerate(inputs):
            provided = None
            if think_lengths is not None and idx < len(think_lengths):
                provided = think_lengths[idx]
            if isinstance(provided, int) and provided >= 0:
                resolved.append(provided)
            else:
                resolved.append(self._calculate_think_length(text))
        return resolved

    @staticmethod
    def _compute_evaluator_mean(reward_dict: dict[str, Any]) -> float:
        dims = ("soundness", "faithfulness", "adherence")
        values = [
            float(reward_dict.get(dim, 0.0))
            for dim in dims
            if isinstance(reward_dict.get(dim, 0.0), (int, float, bool))
        ]
        if len(values) < len(dims):
            values += [0.0] * (len(dims) - len(values))
        return sum(values) / len(dims)

    def _compute_final_rollout_score(
        self,
        reward_dict: dict[str, Any],
        think_length: int,
        format_penalty: float,
    ) -> float:
        evaluator_mean = self._compute_evaluator_mean(reward_dict)
        return evaluator_mean + format_penalty - self.think_length_alpha * float(think_length)

    def _allocate_session_id(
        self,
        req: SessionCreateRequest,
        effective_exp: str,
        run_state: RunState,
    ) -> str:
        """Pick session id; caller must hold ``sessions_lock``."""
        if req.session_id is not None and str(req.session_id).strip() != "":
            sid = _safe_path_segment(req.session_id)
            if not sid:
                raise HTTPException(
                    status_code=400,
                    detail="`session_id` is empty after sanitization.",
                )
            if sid in run_state.sessions:
                raise HTTPException(
                    status_code=409,
                    detail=f"Session `{sid}` already exists in this run.",
                )
            return sid
        run_dir = (
            self.session_client_root
            / _safe_path_segment(effective_exp)
            / _safe_path_segment(run_state.run_name)
        )
        max_idx = _max_session_numeric_index(
            run_dir, set(run_state.sessions.keys())
        )
        return f"session_{max_idx + 1}"

    async def create_session(self, req: SessionCreateRequest) -> str:
        task_set_name, task_split_name = _resolve_task_scope(req.domain)
        tasks = load_tasks(task_set_name, task_split_name=task_split_name)
        task = next((t for t in tasks if t.id == req.task_id), None)
        if task is None:
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Task `{req.task_id}` not found in task_set `{task_set_name}` "
                    f"(split={task_split_name})."
                ),
            )

        req_run_id = str(req.run_id).strip()
        if not req_run_id:
            raise HTTPException(
                status_code=400,
                detail="`run_id` is required. Create a run with POST /run/new first.",
            )
        session_id: Optional[str] = None

        async with self.sessions_lock:
            run_state = self.runs.get(req_run_id)
            if run_state is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Run `{req_run_id}` not found. Create it with POST /run/new first.",
                )
            effective_exp = (
                _safe_path_segment(req.exp_name) if req.exp_name else run_state.exp_name
            )
            session_id = self._allocate_session_id(req, effective_exp, run_state)
            run_state.sessions[session_id] = SESSION_ID_PLACEHOLDER

        try:
            user_goal_state = task.user_scenario.user_goal_state_v1 or {}
            simulator = SftStackUserSimulatorV0(
                tools=None,
                instructions=str(task.user_scenario.instructions),
                user_goal_state=user_goal_state,
                user_llm="",
                user_llm_args={},
            )
            runtime, first_agent_message = build_agent_runtime(
                domain=task_set_name,
                task=task,
                agent_implementation=self.agent_implementation,
                agent_llm=self.agent_llm,
                agent_llm_args=self.agent_llm_args,
            )

            session = SessionRecord(
                session_id=session_id,
                domain=req.domain,
                task_set_name=task_set_name,
                task_split_name=task_split_name,
                task=task,
                trial=req.trial,
                runtime=runtime,
                simulator=simulator,
                max_turns=self.max_turns,
                run_id=run_state.run_id,
                run_name=run_state.run_name,
                exp_name=effective_exp,
            )
            session.status_trace.append(
                {
                    "timestamp": _now_iso(),
                    "from": None,
                    "to": SessionStatus.INIT.value,
                    "reason": "session created",
                }
            )

            async with self.sessions_lock:
                run_state.sessions[session_id] = session
        except Exception:
            async with self.sessions_lock:
                if session_id is not None:
                    rs = self.runs.get(req_run_id)
                    if rs and rs.sessions.get(session_id) is SESSION_ID_PLACEHOLDER:
                        del rs.sessions[session_id]
            raise

        try:
            await self._set_status(session, SessionStatus.AGENT_PROCESSING, "initial agent turn")
            async with session.lock:
                # Keep exactly the same initial behavior as Orchestrator:
                # first assistant message is deterministic default greeting.
                session.state.messages.append(first_agent_message)
                await self._set_status(
                    session,
                    SessionStatus.WAIT_TASK_A,
                    "initial agent reply ready",
                )
                session.client_data_events.append(
                    {
                        "timestamp": _now_iso(),
                        "kind": "session_created",
                        "request": req.model_dump(mode="json"),
                        "first_agent_message": _message_to_record_dict(
                            first_agent_message, 0
                        ),
                    }
                )
            await self._flush_session_client_data_file(session)
            return session_id
        except Exception as exc:
            async with session.lock:
                session.error = str(exc)
                await self._set_status(session, SessionStatus.ERROR, "create session failed")
                session.ended_at = _now_iso()
                session.client_data_events.append(
                    {
                        "timestamp": _now_iso(),
                        "kind": "session_create_failed",
                        "error": str(exc),
                        "request": req.model_dump(mode="json"),
                    }
                )
                await self._persist_session_simulation(session, session_lock_held=True)
            raise HTTPException(
                status_code=500,
                detail=f"Failed to initialize session: {exc}",
            ) from exc

    async def get_session(self, run_id: str, session_id: str) -> SessionRecord:
        async with self.sessions_lock:
            run_state = self.runs.get(run_id)
            if run_state is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Run `{run_id}` not found.",
                )
            session = run_state.sessions.get(session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail=f"Session `{session_id}` not found in run `{run_id}`.",
            )
        if session is SESSION_ID_PLACEHOLDER:
            raise HTTPException(
                status_code=503,
                detail="Session is still being created; retry shortly.",
            )
        return session

    async def resolve_session_unique(self, session_id: str) -> str:
        """Resolve run_id when session_id appears in at most one active run (legacy paths)."""
        async with self.sessions_lock:
            matches: list[str] = []
            for rid, rs in self.runs.items():
                if session_id not in rs.sessions:
                    continue
                matches.append(rid)
            if not matches:
                raise HTTPException(
                    status_code=404,
                    detail=f"Session `{session_id}` not found.",
                )
            if len(matches) > 1:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Session `{session_id}` exists in multiple runs {matches}; "
                        "use /run/{{run_id}}/session/{{session_id}}/..."
                    ),
                )
            return matches[0]

    def _find_last_run_id_for_exp(self, exp_name: str) -> Optional[str]:
        """Pick run to stop when run_id omitted: max run_<n> else latest created_at."""
        exp_norm = _safe_path_segment(exp_name)
        matching = [r for r in self.runs.values() if r.exp_name == exp_norm]
        if not matching:
            return None
        best_id: Optional[str] = None
        best_n = -1
        for r in matching:
            m = _RUN_NAME_NUMERIC.match(r.run_name)
            if m:
                n = int(m.group(1))
                if n > best_n:
                    best_n = n
                    best_id = r.run_id
        if best_id is not None:
            return best_id
        return max(matching, key=lambda x: x.created_at).run_id

    async def stop_run(self, req: RunStopRequest) -> RunStopResponse:
        exp = _safe_path_segment(req.exp_name) if req.exp_name else self.exp_name
        async with self.sessions_lock:
            if req.run_id is not None and str(req.run_id).strip() != "":
                rid = str(req.run_id).strip()
                rs = self.runs.get(rid)
                if rs is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Run `{rid}` not found.",
                    )
                if req.exp_name is not None and _safe_path_segment(rs.exp_name) != exp:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Run `{rid}` does not belong to exp `{exp}`.",
                    )
            else:
                rid = self._find_last_run_id_for_exp(exp)
                if rid is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"No active run under exp `{exp}`.",
                    )
                rs = self.runs[rid]

            old_sessions = list(rs.sessions.values())
            exp_saved = rs.exp_name
            name_saved = rs.run_name
            del self.runs[rid]

            if self._last_run_id == rid:
                if self.runs:
                    self._last_run_id = max(
                        self.runs.values(), key=lambda r: r.created_at
                    ).run_id
                else:
                    self._last_run_id = ""

        cancelled = 0
        for session in old_sessions:
            if session is SESSION_ID_PLACEHOLDER:
                continue
            cancelled += 1
            if session.agent_task is not None and not session.agent_task.done():
                session.agent_task.cancel()
        for session in old_sessions:
            if session is SESSION_ID_PLACEHOLDER:
                continue
            if session.agent_task is not None:
                try:
                    await session.agent_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass

        logger.info(
            f"Stopped run run_id={rid} run_name={name_saved} exp_name={exp_saved} "
            f"cancelled_sessions={cancelled}"
        )
        return RunStopResponse(
            stopped_run_id=rid,
            run_name=name_saved,
            exp_name=exp_saved,
            cancelled_sessions=cancelled,
        )

    async def _set_status(
        self,
        session: SessionRecord,
        status: SessionStatus,
        reason: str,
    ) -> None:
        old_status = session.status
        session.status = status
        session.updated_at = _now_iso()
        session.status_trace.append(
            {
                "timestamp": session.updated_at,
                "from": old_status.value if isinstance(old_status, SessionStatus) else None,
                "to": status.value,
                "reason": reason,
            }
        )

    def _build_session_artifact(self, session: SessionRecord) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [
            _message_to_record_dict(msg, idx) for idx, msg in enumerate(session.state.messages)
        ]
        return {
            "session_id": session.session_id,
            "domain": session.domain,
            "task_set_name": session.task_set_name,
            "task_split_name": session.task_split_name,
            "task_id": session.task.id,
            "trial": session.trial,
            "status": session.status.value,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
            "ended_at": session.ended_at,
            "stop_reason": session.stop_reason,
            "steps": session.step,
            "max_turns": session.max_turns,
            "reward_a_history": session.reward_a_history,
            "reward_b_history": session.reward_b_history,
            "num_tool_errors": session.runtime.num_errors,
            "status_trace": session.status_trace,
            "stack_logs": session.stack_logs,
            "agent_calls": session.agent_calls,
            "task_reward": session.task_reward,
            "task_reward_info": session.task_reward_info,
            "task_reward_error": session.task_reward_error,
            "messages": messages,
        }

    def _resolve_termination_reason(self, session: SessionRecord) -> TerminationReason:
        if session.stop_reason == "AGENT_STOP":
            return TerminationReason.AGENT_STOP
        if session.stop_reason == "STOP_TOKEN":
            return TerminationReason.USER_STOP
        if session.stop_reason == "MAX_TURNS":
            return TerminationReason.MAX_STEPS
        if session.status == SessionStatus.ERROR:
            return TerminationReason.AGENT_ERROR
        return TerminationReason.USER_STOP

    def _compute_task_reward(self, session: SessionRecord) -> None:
        if session.task_reward is not None or session.task_reward_info is not None:
            return
        if session.status != SessionStatus.COMPLETED:
            return
        try:
            start_dt = datetime.fromisoformat(session.created_at)
            end_dt = datetime.fromisoformat(session.ended_at or session.updated_at)
            duration = max((end_dt - start_dt).total_seconds(), 0.0)
            simulation = SimulationRun(
                id=session.session_id,
                task_id=session.task.id,
                timestamp=session.created_at,
                start_time=session.created_at,
                end_time=session.ended_at or session.updated_at,
                duration=duration,
                termination_reason=self._resolve_termination_reason(session),
                messages=copy.deepcopy(session.state.messages),
                trial=session.trial,
                seed=None,
            )
            reward_info = evaluate_simulation(
                simulation=simulation,
                task=session.task,
                evaluation_type=EvaluationType.ALL,
                solo_mode=(self.agent_implementation == "llm_agent_solo"),
                domain=session.task_set_name,
            )
            session.task_reward = reward_info.reward
            session.task_reward_info = reward_info.model_dump()
            session.task_reward_error = None
        except Exception as exc:
            session.task_reward = None
            session.task_reward_info = None
            session.task_reward_error = str(exc)

    async def _persist_session_simulation(
        self,
        session: SessionRecord,
        *,
        session_lock_held: bool = False,
    ) -> None:
        if session.simulation_saved:
            await self._flush_session_client_data_file(
                session, lock_held=session_lock_held
            )
            return
        if session.status == SessionStatus.COMPLETED:
            await asyncio.to_thread(self._compute_task_reward, session)
        artifact = self._build_session_artifact(session)
        async with self.save_file_lock:
            await asyncio.to_thread(
                self._append_simulation_to_batch_file,
                self.batch_save_path,
                artifact,
            )
        session.simulation_saved = True
        await self._flush_session_client_data_file(session, lock_held=session_lock_held)

    @staticmethod
    def _write_json_file(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)

    def _session_client_data_path(self, session: SessionRecord) -> Path:
        return (
            self.session_client_root
            / _safe_path_segment(session.exp_name)
            / _safe_path_segment(session.run_name)
            / session.session_id
            / "data.json"
        )

    def _build_session_client_data_payload(self, session: SessionRecord) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [
            _message_to_record_dict(msg, idx) for idx, msg in enumerate(session.state.messages)
        ]
        return {
            "schema_version": 1,
            "exp_name": session.exp_name,
            "run_id": session.run_id,
            "run_name": session.run_name,
            "session_id": session.session_id,
            "domain": session.domain,
            "task_set_name": session.task_set_name,
            "task_split_name": session.task_split_name,
            "task_id": session.task.id,
            "trial": session.trial,
            "task": session.task.model_dump(mode="json"),
            "events": session.client_data_events,
            "snapshot": {
                "status": session.status.value,
                "step": session.step,
                "done": session.done,
                "error": session.error,
                "messages": messages,
                "status_trace": session.status_trace,
                "stack_logs": session.stack_logs,
                "reward_a_history": session.reward_a_history,
                "reward_b_history": session.reward_b_history,
                "stage1_context": session.stage1_context,
                "agent_calls": session.agent_calls,
                "task_reward": session.task_reward,
                "task_reward_info": session.task_reward_info,
                "task_reward_error": session.task_reward_error,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
                "ended_at": session.ended_at,
                "stop_reason": session.stop_reason,
            },
        }

    @staticmethod
    def _sync_write_session_client_data(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Unique tmp name: concurrent flushes (e.g. after _append_client_event releases lock)
        # must not share path.with_suffix(".json.tmp") or os.replace races → FileNotFoundError.
        tmp_path = path.parent / f"{path.name}.tmp.{uuid.uuid4().hex}"
        try:
            with open(tmp_path, "w", encoding="utf-8") as fp:
                json.dump(payload, fp, ensure_ascii=False, indent=2)
            os.replace(tmp_path, path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    async def _flush_session_client_data_file(
        self,
        session: SessionRecord,
        *,
        lock_held: bool = False,
    ) -> None:
        # Hold session.lock through the disk write when we acquire it here: otherwise two flushes
        # could snapshot under lock, release, then complete os.replace in reverse order and the
        # older payload would overwrite the newer on disk (lost events).
        if lock_held:
            path = self._session_client_data_path(session)
            payload = self._build_session_client_data_payload(session)
            await asyncio.to_thread(self._sync_write_session_client_data, path, payload)
        else:
            async with session.lock:
                path = self._session_client_data_path(session)
                payload = self._build_session_client_data_payload(session)
                await asyncio.to_thread(self._sync_write_session_client_data, path, payload)

    async def _append_client_event(
        self,
        session: SessionRecord,
        kind: str,
        payload: dict[str, Any],
    ) -> None:
        async with session.lock:
            session.client_data_events.append(
                {
                    "timestamp": _now_iso(),
                    "kind": kind,
                    **payload,
                }
            )
        await self._flush_session_client_data_file(session)

    async def start_new_run(self, req: RunNewRequest) -> RunNewResponse:
        async with self.sessions_lock:
            if req.exp_name is not None:
                self.exp_name = _safe_path_segment(req.exp_name)
            exp_dir = self.session_client_root / _safe_path_segment(self.exp_name)

            if req.run_name is not None and str(req.run_name).strip() != "":
                rn = _safe_path_segment(req.run_name)
                if not rn:
                    raise HTTPException(
                        status_code=400,
                        detail="`run_name` is empty after sanitization.",
                    )
                for rs in self.runs.values():
                    if rs.exp_name == self.exp_name and rs.run_name == rn:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                f"Active run already uses run_name={rn!r} under "
                                f"exp_name={self.exp_name!r} (directory may not exist yet)."
                            ),
                        )
                target = exp_dir / rn
                if target.exists():
                    raise HTTPException(
                        status_code=409,
                        detail=f"Run directory already exists: {target}",
                    )
                new_run_name = rn
            else:
                active_names = [
                    rs.run_name
                    for rs in self.runs.values()
                    if rs.exp_name == self.exp_name
                ]
                new_run_name = _next_run_name_from_exp_dir(exp_dir, active_names)

            new_run_id = str(uuid.uuid4())
            self.runs[new_run_id] = RunState(new_run_id, new_run_name, self.exp_name)
            self._last_run_id = new_run_id

        logger.info(
            f"Started new run run_id={new_run_id} run_name={new_run_name} exp_name={self.exp_name}"
        )
        return RunNewResponse(
            run_id=new_run_id,
            run_name=new_run_name,
            exp_name=self.exp_name,
        )

    def _build_batch_file_payload(self) -> dict[str, Any]:
        now = _now_iso()
        return {
            "timestamp": now,
            "main_task_name": self.main_task_name,
            "simulation_file_name": self.simulation_file_name,
            "info": {
                "agent_backend": self.agent_backend,
                "agent_implementation": self.agent_implementation,
                "agent_llm": self.agent_llm,
                "agent_llm_args": self.agent_llm_args,
                "evaluator_vllm_url": self.evaluator_vllm_url,
                "debug_mode": self.debug_mode,
            },
            "simulations": [],
        }

    def _append_simulation_to_batch_file(
        self,
        path: Path,
        simulation_payload: dict[str, Any],
    ) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_suffix(path.suffix + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)

        with open(lock_path, "a", encoding="utf-8") as lock_fp:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
            try:
                if path.exists():
                    with open(path, "r", encoding="utf-8") as fp:
                        ckpt = json.load(fp)
                    if not isinstance(ckpt, dict):
                        raise ValueError(f"Invalid checkpoint format: expected dict, got {type(ckpt)}")
                else:
                    ckpt = self._build_batch_file_payload()

                simulations = ckpt.get("simulations")
                if not isinstance(simulations, list):
                    simulations = []
                    ckpt["simulations"] = simulations

                # Dedupe by (task_id, trial): keep only one simulation per (task_id, trial).
                # Remove any existing entry with same task_id and trial so the new one replaces it.
                payload_task_id = simulation_payload.get("task_id")
                payload_trial = simulation_payload.get("trial")
                simulations[:] = [
                    item
                    for item in simulations
                    if not (
                        isinstance(item, dict)
                        and item.get("task_id") == payload_task_id
                        and item.get("trial") == payload_trial
                    )
                ]
                simulations.append(simulation_payload)

                ckpt["updated_at"] = _now_iso()
                tmp_path = path.with_suffix(path.suffix + ".tmp")
                with open(tmp_path, "w", encoding="utf-8") as fp:
                    json.dump(ckpt, fp, ensure_ascii=False, indent=2)
                os.replace(tmp_path, path)
            finally:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)

    async def get_status(self, run_id: str, session_id: str) -> SessionStatusResponse:
        session = await self.get_session(run_id, session_id)
        async with session.lock:
            resp = SessionStatusResponse(
                session_id=session_id,
                status=session.status,
                description=STATUS_DESC[session.status],
                step=session.step,
                done=session.done,
                error=session.error,
            )
        await self._append_client_event(
            session,
            "get_status",
            {"response": resp.model_dump(mode="json")},
        )
        return resp

    async def get_prompt(self, run_id: str, session_id: str) -> PromptResponse:
        session = await self.get_session(run_id, session_id)
        async with session.lock:
            if session.status == SessionStatus.WAIT_TASK_A:
                prompt = self._build_stage1_prompt(session)
            elif session.status == SessionStatus.WAIT_TASK_B:
                prompt = self._build_stage2_prompt(session)
            elif session.status == SessionStatus.COMPLETED:
                raise HTTPException(
                    status_code=409,
                    detail="Session already completed, no further prompt.",
                )
            elif session.status == SessionStatus.ERROR:
                raise HTTPException(
                    status_code=500,
                    detail=f"Session is in ERROR state: {session.error}",
                )
            else:
                raise HTTPException(
                    status_code=409,
                    detail=f"Session is `{session.status.value}`, prompt not ready.",
                )
            resp = PromptResponse(
                session_id=session_id,
                status=session.status,
                prompt=prompt,
            )
        await self._append_client_event(
            session,
            "get_prompt",
            {"response": resp.model_dump(mode="json")},
        )
        return resp

    def _build_stage1_prompt(self, session: SessionRecord) -> list[dict[str, str]]:
        common_messages = session.simulator._build_common_messages(session.state)
        if common_messages and common_messages[0]["role"] == "system":
            tool_defs = _get_tool_definitions_json()
            common_messages[0]["content"] = (
                f"{common_messages[0]['content']}\n\nAvailable Tools:\n{tool_defs}"
            )
        stack_before_json = session.simulator.agenda.get_view()
        common_messages.append(
            {
                "role": "system",
                "content": (
                    "OBSERVATION:\n"
                    "Current Agenda Stack:\n"
                    f"{stack_before_json}\n\n"
                    "Please generate the thought process and stack operations."
                ),
            }
        )
        return common_messages

    def _build_stage2_prompt(self, session: SessionRecord) -> list[dict[str, str]]:
        common_messages = session.simulator._build_common_messages(session.state)
        stack_after_json = session.simulator.agenda.get_view()
        common_messages.append(
            {
                "role": "system",
                "content": (
                    "STATE UPDATE:\n"
                    "The stack has been updated based on your decision.\n"
                    "Current Agenda Stack:\n"
                    f"{stack_after_json}\n\n"
                    "Please generate the natural language response."
                ),
            }
        )
        return common_messages

    async def action_stack(
        self, run_id: str, session_id: str, req: StackActionRequest
    ) -> StackActionResponse:
        session = await self.get_session(run_id, session_id)
        async with session.lock:
            if session.status != SessionStatus.WAIT_TASK_A:
                raise HTTPException(
                    status_code=409,
                    detail=f"Current status is `{session.status.value}`, expected WAIT_TASK_A.",
                )

            inputs = _normalize_rollout_inputs(req.inputs, req.stack_ops_text)
            if not inputs:
                raise HTTPException(status_code=400, detail="`inputs` cannot be empty.")
            if req.num_rollouts <= 0:
                raise HTTPException(status_code=400, detail="`num_rollouts` must be > 0.")
            if req.num_rollouts != len(inputs):
                logger.warning(
                    f"Session {session_id} stack num_rollouts mismatch: "
                    f"declared={req.num_rollouts}, actual={len(inputs)}"
                )

            think_lengths = self._resolve_think_lengths(inputs, req.think_lengths)
            stack_before = _safe_json_list_from_stack_view(session.simulator.agenda.get_view())

            scored_rollouts = await asyncio.gather(
                *[
                    self._score_stack_rollout(session, text, think_lengths[idx], stack_before)
                    for idx, text in enumerate(inputs)
                ]
            )
            scores = [float(item["final_score"]) for item in scored_rollouts]
            selected_index = _select_best_index(scores)
            selected_rollout = scored_rollouts[selected_index]

            raw_selected_text = inputs[selected_index]
            selected_stage1_details = selected_rollout.get("stage1_details")
            if selected_stage1_details is None:
                try:
                    selected_stage1_details = self._execute_stack_ops(
                        session,
                        raw_selected_text,
                        commit=True,
                    )
                except HTTPException as exc:
                    logger.warning(
                        f"Session {session_id} selected stack rollout failed when committing: {exc.detail}"
                    )
                    if self.stack_ops_strict:
                        raise
                    selected_stage1_details = {
                        "reasoning": "",
                        "operations": [],
                        "logs": [f"Fallback WAIT due to stack parse/exec error: {exc.detail}"],
                        "raw_output": raw_selected_text,
                        "attempts": 1,
                        "failed_attempts": 1,
                    }
                    session.stack_logs.append(
                        {
                            "timestamp": _now_iso(),
                            "type": "stack_ops_fallback_wait",
                            "operations": [],
                            "logs": selected_stage1_details["logs"],
                        }
                    )
            else:
                # Hard-pruning: only commit the selected branch.
                try:
                    self._execute_stack_ops(session, raw_selected_text, commit=True)
                except HTTPException as exc:
                    logger.warning(
                        f"Session {session_id} selected stack rollout commit failed: {exc.detail}"
                    )
                    if self.stack_ops_strict:
                        raise
                    selected_stage1_details = {
                        "reasoning": "",
                        "operations": [],
                        "logs": [f"Fallback WAIT due to stack parse/exec error: {exc.detail}"],
                        "raw_output": raw_selected_text,
                        "attempts": 1,
                        "failed_attempts": 1,
                    }
                    session.stack_logs.append(
                        {
                            "timestamp": _now_iso(),
                            "type": "stack_ops_fallback_wait",
                            "operations": [],
                            "logs": selected_stage1_details["logs"],
                        }
                    )

            stack_after = _safe_json_list_from_stack_view(session.simulator.agenda.get_view())
            session.stage1_context = {
                "stack_before": stack_before,
                "stack_after": stack_after,
                "stage1_details": selected_stage1_details,
                "rollout_scores": scores,
                "selected_index": selected_index,
            }
            session.reward_a_history.append(
                {
                    "selected_final_score": scores[selected_index],
                    "scores": scores,
                    "selected_dimension_scores": scored_rollouts[selected_index].get(
                        "dimension_scores"
                    )
                    or {},
                }
            )
            await self._set_status(session, SessionStatus.WAIT_TASK_B, "stack rollout selected")
            resp = StackActionResponse(
                scores=scores,
                selected_index=selected_index,
                is_done=session.done,
                current_status=session.status,
            )
            session.client_data_events.append(
                {
                    "timestamp": _now_iso(),
                    "kind": "action_stack",
                    "request": req.model_dump(mode="json"),
                    "response": resp.model_dump(mode="json"),
                    "rollout_evaluations": [
                        {
                            "final_score": float(sr.get("final_score", 0.0)),
                            "stage1_details": sr.get("stage1_details"),
                            "dimension_scores": sr.get("dimension_scores") or {},
                        }
                        for sr in scored_rollouts
                    ],
                }
            )
        await self._flush_session_client_data_file(session)
        return resp

    async def _score_stack_rollout(
        self,
        session: SessionRecord,
        rollout_text: str,
        think_length: int,
        stack_before: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not _stack_rollout_format_valid(rollout_text):
            final_score = self._compute_final_rollout_score(
                reward_dict={},
                think_length=think_length,
                format_penalty=-1.0,
            )
            return {
                "final_score": final_score,
                "stage1_details": None,
                "dimension_scores": {},
            }

        try:
            stage1_details = self._execute_stack_ops(session, rollout_text, commit=False)
        except HTTPException:
            final_score = self._compute_final_rollout_score(
                reward_dict={},
                think_length=think_length,
                format_penalty=-1.0,
            )
            return {
                "final_score": final_score,
                "stage1_details": None,
                "dimension_scores": {},
            }

        try:
            reward_dict = await self._evaluate_stage1_reward(
                session, stage1_details, stack_before
            )
        except Exception:
            # Evaluator HTTP errors / timeouts must not take down the whole endpoint (500).
            logger.exception(
                "Stack evaluator failed for session {}",
                session.session_id,
            )
            reward_dict = {}
        final_score = self._compute_final_rollout_score(
            reward_dict=reward_dict,
            think_length=think_length,
            format_penalty=0.0,
        )
        return {
            "final_score": final_score,
            "stage1_details": stage1_details,
            "dimension_scores": dict(reward_dict),
        }

    def _parse_tool_calls_from_text(self, stack_ops_text: str) -> tuple[str, list[dict[str, Any]]]:
        reasoning, tool_call_content = parse_llm_output(stack_ops_text, "tool_call")
        if not tool_call_content:
            return reasoning, []
        payload = None
        parse_error = None
        for parser in (
            lambda s: json.loads(s),
            lambda s: ast.literal_eval(s),
        ):
            try:
                payload = parser(tool_call_content)
                break
            except Exception as exc:
                parse_error = exc
                continue
        if payload is None:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid tool_call JSON/content: {parse_error}",
            ) from parse_error
        if isinstance(payload, dict):
            payload = [payload]
        if not isinstance(payload, list):
            raise HTTPException(status_code=400, detail="tool_call payload must be a list.")
        normalized: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            if "function" in item and isinstance(item["function"], dict):
                name = item["function"].get("name")
                arguments = item["function"].get("arguments", {})
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        arguments = {}
                normalized.append({"name": name, "arguments": arguments or {}})
            else:
                normalized.append(
                    {"name": item.get("name"), "arguments": item.get("arguments", {}) or {}}
                )
        return reasoning, normalized

    def _execute_stack_ops(
        self,
        session: SessionRecord,
        stack_ops_text: str,
        commit: bool = True,
    ) -> dict[str, Any]:
        reasoning, tool_calls = self._parse_tool_calls_from_text(stack_ops_text)
        temp_agenda = copy.deepcopy(session.simulator.agenda)
        execution_logs: list[str] = []
        operations_data: list[dict[str, Any]] = []
        extracted_thoughts = [reasoning] if reasoning else []

        if not tool_calls:
            stage1_details = {
                "reasoning": reasoning,
                "operations": [],
                "logs": ["No tool calls - Implicit WAIT"],
                "raw_output": stack_ops_text,
                "attempts": 1,
                "failed_attempts": 0,
            }
            if commit:
                session.stack_logs.append(
                    {
                        "timestamp": _now_iso(),
                        "type": "stack_ops",
                        "operations": [],
                        "logs": stage1_details["logs"],
                    }
                )
            return stage1_details

        try:
            for tool_call in tool_calls:
                func_name = tool_call.get("name")
                args = tool_call.get("arguments", {}) or {}
                if not func_name:
                    continue
                if func_name == "think":
                    thought_content = args.get("thought", "")
                    if thought_content:
                        extracted_thoughts.append(thought_content)
                    session.simulator._execute_tool_on_instance(temp_agenda, func_name, args)
                    continue
                operations_data.append({"op": func_name, "args": args})
                log = session.simulator._execute_tool_on_instance(temp_agenda, func_name, args)
                execution_logs.append(log)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Failed to execute stack operation: {exc}",
            ) from exc

        if commit:
            session.simulator.agenda = temp_agenda
        stage1_details = {
            "reasoning": "\n".join(extracted_thoughts) if extracted_thoughts else "",
            "operations": operations_data,
            "logs": execution_logs,
            "raw_output": stack_ops_text,
            "attempts": 1,
            "failed_attempts": 0,
        }
        if commit:
            session.stack_logs.append(
                {
                    "timestamp": _now_iso(),
                    "type": "stack_ops",
                    "operations": operations_data,
                    "logs": execution_logs,
                }
            )
        return stage1_details

    async def _evaluate_stage1_reward(
        self,
        session: SessionRecord,
        stage1_details: dict[str, Any],
        stack_before: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.debug_mode:
            return {"soundness": 0.0, "faithfulness": 1.0, "adherence": 1.0}

        stack_ops = stage1_details.get("operations", [])
        last_agent_message, history = _extract_latest_agent_and_history(session.state.messages)
        params = {
            "user_goal": str(session.task.user_scenario.instructions),
            "conversation_history": history,
            "agent_last_message": last_agent_message,
            "stack_before": json.dumps(stack_before, ensure_ascii=False, indent=2),
            "reasoning_stage1": stage1_details.get("reasoning", ""),
            "user_simulator_ops": json.dumps(stack_ops, ensure_ascii=False, indent=2),
        }
        prompt = build_stack_logic_evaluator_prompt(params)
        raw = await self._chat_completion(
            api_base=self.evaluator_vllm_url,
            model=self.evaluator_model_id or "",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=1024,
        )
        details = self._parse_eval_output(raw)
        return _extract_score_dict(details)

    def _parse_eval_output(self, raw_response: dict[str, Any]) -> dict[str, Any]:
        choices = raw_response.get("choices", [])
        if not choices:
            return {"overall_pass": False, "error": "empty evaluator response"}
        content = choices[0].get("message", {}).get("content", "") or ""
        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.DOTALL)
        if json_match:
            json_str = json_match.group(1)
        else:
            obj_match = re.search(r"\{.*\}", content, re.DOTALL)
            json_str = obj_match.group(0) if obj_match else content.strip()
        try:
            parsed = json.loads(json_str)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        return {"overall_pass": False, "raw_output": content}

    async def action_nlg(
        self, run_id: str, session_id: str, req: NlgActionRequest
    ) -> NlgActionResponse:
        session = await self.get_session(run_id, session_id)

        async with session.lock:
            if session.status != SessionStatus.WAIT_TASK_B:
                raise HTTPException(
                    status_code=409,
                    detail=f"Current status is `{session.status.value}`, expected WAIT_TASK_B.",
                )
            stage1_details = session.stage1_context.get("stage1_details", {})
            stack_after = session.stage1_context.get("stack_after", [])
            inputs = _normalize_rollout_inputs(req.inputs, req.nlg_text)
            if not inputs:
                raise HTTPException(status_code=400, detail="`inputs` cannot be empty.")
            if req.num_rollouts <= 0:
                raise HTTPException(status_code=400, detail="`num_rollouts` must be > 0.")
            if req.num_rollouts != len(inputs):
                logger.warning(
                    f"Session {session_id} nlg num_rollouts mismatch: "
                    f"declared={req.num_rollouts}, actual={len(inputs)}"
                )

            think_lengths = self._resolve_think_lengths(inputs, req.think_lengths)
            scored_rollouts = await asyncio.gather(
                *[
                    self._score_nlg_rollout(
                        session=session,
                        rollout_text=text,
                        think_length=think_lengths[idx],
                        stage1_details=stage1_details,
                        stack_after=stack_after,
                    )
                    for idx, text in enumerate(inputs)
                ]
            )
            scores = [float(item["final_score"]) for item in scored_rollouts]
            selected_index = _select_best_index(scores)
            selected = scored_rollouts[selected_index]

            selected_raw_text = inputs[selected_index]
            reasoning_stage2 = str(selected.get("reasoning_stage2", ""))
            final_response = str(selected.get("final_response", "")).strip()
            if not final_response:
                _, parsed_nlg_response = parse_llm_output(selected_raw_text, "response")
                final_response = parsed_nlg_response or _strip_think_blocks(selected_raw_text)
                if not final_response:
                    final_response = selected_raw_text.strip()

            user_msg = UserMessage(
                role="user",
                content=final_response,
                stack_operations=stage1_details,
                response_generation={
                    "reasoning": reasoning_stage2,
                    "response": final_response,
                    "raw_output": selected_raw_text,
                },
            )
            session.state.messages.append(user_msg)
            session.reward_b_history.append(
                {
                    "selected_final_score": scores[selected_index],
                    "scores": scores,
                    "selected_dimension_scores": scored_rollouts[selected_index].get(
                        "dimension_scores"
                    )
                    or {},
                }
            )
            session.step += 1

            done = False
            if _contains_stop_token(final_response):
                done = True
                session.done = True
                session.stop_reason = "STOP_TOKEN"
                await self._set_status(session, SessionStatus.COMPLETED, "user stop token")
                session.ended_at = _now_iso()
            elif session.step >= session.max_turns:
                done = True
                session.done = True
                session.stop_reason = "MAX_TURNS"
                await self._set_status(session, SessionStatus.COMPLETED, "max turns reached")
                session.ended_at = _now_iso()
            else:
                await self._set_status(
                    session,
                    SessionStatus.AGENT_PROCESSING,
                    "nlg received, running agent in background",
                )
                session.agent_task = asyncio.create_task(
                    self._background_agent_turn(session.run_id, session.session_id)
                )

            resp = NlgActionResponse(
                scores=scores,
                selected_index=selected_index,
                is_done=done,
                current_status=session.status,
            )
            session.client_data_events.append(
                {
                    "timestamp": _now_iso(),
                    "kind": "action_nlg",
                    "request": req.model_dump(mode="json"),
                    "response": resp.model_dump(mode="json"),
                    "rollout_evaluations": [
                        {
                            "final_score": float(sr.get("final_score", 0.0)),
                            "reasoning_stage2": sr.get("reasoning_stage2"),
                            "final_response": sr.get("final_response"),
                            "dimension_scores": sr.get("dimension_scores") or {},
                        }
                        for sr in scored_rollouts
                    ],
                }
            )

            if session.done and session.status == SessionStatus.COMPLETED:
                await self._persist_session_simulation(
                    session, session_lock_held=True
                )
            else:
                await self._flush_session_client_data_file(session, lock_held=True)
        return resp

    async def _score_nlg_rollout(
        self,
        session: SessionRecord,
        rollout_text: str,
        think_length: int,
        stage1_details: dict[str, Any],
        stack_after: list[dict[str, Any]],
    ) -> dict[str, Any]:
        reasoning_stage2, parsed_nlg_response = parse_llm_output(rollout_text, "response")
        final_response = parsed_nlg_response or _strip_think_blocks(rollout_text)
        if not final_response:
            final_response = rollout_text.strip()

        stack_len = session.simulator.agenda.get_stack_len()
        if stack_len > 1 and _contains_stop_token(final_response):
            final_response = _strip_stop_token(final_response)

        # Non-empty user-facing reply is enough; think / tagged response is optional.
        has_valid_format = bool(final_response.strip())
        if not has_valid_format:
            final_score = self._compute_final_rollout_score(
                reward_dict={},
                think_length=think_length,
                format_penalty=-1.0,
            )
            return {
                "final_score": final_score,
                "reasoning_stage2": reasoning_stage2,
                "final_response": final_response,
                "dimension_scores": {},
            }

        try:
            reward_dict = await self._evaluate_stage2_reward(
                session=session,
                stage1_details=stage1_details,
                stack_after=stack_after,
                nlg_text=final_response,
                reasoning_stage2=reasoning_stage2,
            )
        except Exception:
            logger.exception(
                "NLG evaluator failed for session {}",
                session.session_id,
            )
            reward_dict = {}
        final_score = self._compute_final_rollout_score(
            reward_dict=reward_dict,
            think_length=think_length,
            format_penalty=0.0,
        )
        return {
            "final_score": final_score,
            "reasoning_stage2": reasoning_stage2,
            "final_response": final_response,
            "dimension_scores": dict(reward_dict),
        }

    async def _evaluate_stage2_reward(
        self,
        session: SessionRecord,
        stage1_details: dict[str, Any],
        stack_after: list[dict[str, Any]],
        nlg_text: str,
        reasoning_stage2: str,
    ) -> dict[str, Any]:
        if self.debug_mode:
            return {"soundness": 0.0, "faithfulness": 1.0, "adherence": 1.0}

        last_agent_message, history = _extract_latest_agent_and_history(session.state.messages)
        params = {
            "user_goal": str(session.task.user_scenario.instructions),
            "conversation_history": history,
            "agent_last_message": last_agent_message,
            "stack_after": json.dumps(stack_after, ensure_ascii=False, indent=2),
            "reasoning_stage2": reasoning_stage2,
            "user_simulator_response": nlg_text,
        }
        prompt = build_nlg_consistency_evaluator_prompt(params)
        raw = await self._chat_completion(
            api_base=self.evaluator_vllm_url,
            model=self.evaluator_model_id or "",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=1024,
        )
        details = self._parse_eval_output(raw)
        return _extract_score_dict(details)

    async def _background_agent_turn(self, run_id: str, session_id: str) -> None:
        session = await self.get_session(run_id, session_id)
        try:
            emitted_messages, done = await asyncio.to_thread(
                run_agent_until_user_visible_message,
                session.runtime,
                session.state.messages[-1],
            )
            async with session.lock:
                if session.status in {SessionStatus.COMPLETED, SessionStatus.ERROR}:
                    return
                for msg in emitted_messages:
                    session.state.messages.append(msg)
                session.agent_calls.append(
                    {
                        "timestamp": _now_iso(),
                        "backend": self.agent_backend,
                        "agent_impl": self.agent_implementation,
                        "model": self.agent_model_id,
                        "emitted_count": len(emitted_messages),
                        "tool_error_count": session.runtime.num_errors,
                    }
                )
                slice_msgs = session.state.messages[-len(emitted_messages) :]
                session.client_data_events.append(
                    {
                        "timestamp": _now_iso(),
                        "kind": "agent_background_turn",
                        "done": done,
                        "emitted_messages": [
                            _message_to_record_dict(m, idx)
                            for idx, m in enumerate(slice_msgs)
                        ],
                    }
                )
                if done:
                    session.done = True
                    session.stop_reason = "AGENT_STOP"
                    session.ended_at = _now_iso()
                    await self._set_status(session, SessionStatus.COMPLETED, "agent stop")
                    await self._persist_session_simulation(
                        session, session_lock_held=True
                    )
                    return

                last_message = session.state.messages[-1]
                if isinstance(last_message, AssistantMessage) and not last_message.is_tool_call():
                    await self._set_status(session, SessionStatus.WAIT_TASK_A, "agent reply ready")
                    await self._flush_session_client_data_file(session, lock_held=True)
                    return

                raise RuntimeError(
                    "Agent cycle ended without user-visible assistant message."
                )
        except Exception as exc:
            async with session.lock:
                session.error = str(exc)
                session.done = True
                await self._set_status(session, SessionStatus.ERROR, "agent generation failed")
                session.ended_at = _now_iso()
                session.client_data_events.append(
                    {
                        "timestamp": _now_iso(),
                        "kind": "agent_background_turn_error",
                        "error": str(exc),
                    }
                )
                await self._persist_session_simulation(session, session_lock_held=True)

    async def get_history(self, run_id: str, session_id: str) -> dict[str, Any]:
        session = await self.get_session(run_id, session_id)
        async with session.lock:
            messages = [
                _message_to_record_dict(msg, idx)
                for idx, msg in enumerate(session.state.messages)
            ]
            payload: dict[str, Any] = {
                "session_id": session.session_id,
                "status": session.status,
                "messages": messages,
                "stack_logs": session.stack_logs,
                "status_trace": session.status_trace,
            }
        await self._append_client_event(
            session,
            "get_history",
            {"response": payload},
        )
        return payload

    async def delete_session(self, run_id: str, session_id: str) -> dict[str, Any]:
        async with self.sessions_lock:
            run_state = self.runs.get(run_id)
            if run_state is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Run `{run_id}` not found.",
                )
            session = run_state.sessions.get(session_id)
            if session is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Session `{session_id}` not found in run `{run_id}`.",
                )
            if session is SESSION_ID_PLACEHOLDER:
                del run_state.sessions[session_id]
                return {
                    "run_id": run_id,
                    "session_id": session_id,
                    "deleted": True,
                    "cancelled_during_init": True,
                }
            if session.agent_task is not None and not session.agent_task.done():
                session.agent_task.cancel()
            async with session.lock:
                if not session.simulation_saved:
                    session.ended_at = session.ended_at or _now_iso()
                    await self._persist_session_simulation(
                        session, session_lock_held=True
                    )
                session.client_data_events.append(
                    {
                        "timestamp": _now_iso(),
                        "kind": "session_deleted",
                    }
                )
                path = self._session_client_data_path(session)
                payload = self._build_session_client_data_payload(session)
            del run_state.sessions[session_id]
        await asyncio.to_thread(self._sync_write_session_client_data, path, payload)
        return {"run_id": run_id, "session_id": session_id, "deleted": True}

    async def get_metrics(self, run_id: str, session_id: str) -> dict[str, Any]:
        session = await self.get_session(run_id, session_id)
        async with session.lock:
            if session.status != SessionStatus.COMPLETED:
                raise HTTPException(
                    status_code=409,
                    detail="Metrics are only available after session COMPLETED.",
                )
            if session.task_reward is None and session.task_reward_error is None:
                await asyncio.to_thread(self._compute_task_reward, session)

            reward_a_scalar = sum(_aggregate_scalar_reward(r) for r in session.reward_a_history)
            reward_b_scalar = sum(_aggregate_scalar_reward(r) for r in session.reward_b_history)
            total_turns = len(session.reward_b_history)
            successful_turns = sum(
                1 for r in session.reward_b_history if _aggregate_scalar_reward(r) > 0.5
            )
            task_success_rate = (successful_turns / total_turns) if total_turns > 0 else 0.0

            result = {
                "session_id": session.session_id,
                "domain": session.domain,
                "task_set_name": session.task_set_name,
                "task_split_name": session.task_split_name,
                "task_id": session.task.id,
                "trial": session.trial,
                "status": session.status,
                "total_steps": session.step,
                "total_turns": total_turns,
                "cumulative_reward": {
                    "task_a": reward_a_scalar,
                    "task_b": reward_b_scalar,
                    "total": reward_a_scalar + reward_b_scalar,
                },
                "task_success_rate": task_success_rate,
                "task_reward": session.task_reward,
                "task_reward_info": session.task_reward_info,
                "task_reward_error": session.task_reward_error,
                "stop_reason": session.stop_reason,
            }
        await self._append_client_event(
            session,
            "get_metrics",
            {"response": result},
        )
        return result


def build_app() -> FastAPI:
    agent_backend = os.getenv("AGENT_BACKEND", "vllm")
    agent_implementation = os.getenv("SESSION_AGENT_IMPLEMENTATION", "llm_agent")
    agent_vllm_url = os.getenv("AGENT_VLLM_URL", "http://127.0.0.1:8006/v1")
    agent_llm = os.getenv("SESSION_AGENT_LLM", os.getenv("AGENT_MODEL_ID", "gpt-4.1"))
    agent_llm_args_raw = os.getenv(
        "SESSION_AGENT_LLM_ARGS",
        '{"temperature": 0.2, "max_tokens": 4096}',
    )
    try:
        agent_llm_args = json.loads(agent_llm_args_raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid SESSION_AGENT_LLM_ARGS: {agent_llm_args_raw}"
        ) from exc
    if not isinstance(agent_llm_args, dict):
        raise ValueError("SESSION_AGENT_LLM_ARGS must be a JSON object")
    agent_openai_base_url = os.getenv("AGENT_OPENAI_BASE_URL")
    agent_openai_api_key = os.getenv("AGENT_OPENAI_API_KEY")
    evaluator_vllm_url = os.getenv("EVALUATOR_VLLM_URL", "http://127.0.0.1:8007/v1")
    debug_mode = os.getenv("DEBUG_MODE", "false").lower() in {"1", "true", "yes", "on"}
    agent_model_id = os.getenv("AGENT_MODEL_ID", agent_llm)
    evaluator_model_id = os.getenv("EVALUATOR_MODEL_ID")
    max_turns = int(os.getenv("SESSION_MAX_TURNS", "40"))
    timeout_seconds = int(os.getenv("SESSION_HTTP_TIMEOUT", "120"))
    save_root = os.getenv("SESSION_SAVE_ROOT")
    main_task_name = os.getenv("SESSION_MAIN_TASK_NAME", "session_manager")
    simulation_file_name = os.getenv("SESSION_SIMULATION_FILE_NAME", "simulation.json")
    stack_ops_strict = os.getenv("SESSION_STACK_OPS_STRICT", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    think_length_alpha = float(
        os.getenv("SESSION_THINK_LENGTH_ALPHA", str(DEFAULT_THINK_LENGTH_ALPHA))
    )
    think_tokenizer_path = os.getenv(
        "SESSION_THINK_TOKENIZER_PATH",
        DEFAULT_THINK_TOKENIZER_PATH,
    )

    manager = SessionManager(
        agent_backend=agent_backend,
        agent_implementation=agent_implementation,
        agent_vllm_url=agent_vllm_url,
        agent_llm=agent_llm,
        agent_llm_args=agent_llm_args,
        agent_openai_base_url=agent_openai_base_url,
        agent_openai_api_key=agent_openai_api_key,
        evaluator_vllm_url=evaluator_vllm_url,
        debug_mode=debug_mode,
        agent_model_id=agent_model_id,
        evaluator_model_id=evaluator_model_id,
        max_turns=max_turns,
        timeout_seconds=timeout_seconds,
        save_root=Path(save_root) if save_root else None,
        main_task_name=main_task_name,
        simulation_file_name=simulation_file_name,
        stack_ops_strict=stack_ops_strict,
        think_length_alpha=think_length_alpha,
        think_tokenizer_path=think_tokenizer_path,
    )

    app = FastAPI(title="Tau2 Session Manager Client", version="0.1.0")

    @app.on_event("startup")
    async def _startup() -> None:
        await manager.startup()

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        await manager.shutdown()

    @app.get("/health")
    async def health() -> dict[str, Any]:
        last_rid = manager._last_run_id
        cur = None
        if manager.runs:
            if last_rid in manager.runs:
                cur = manager.runs[last_rid]
            else:
                cur = max(manager.runs.values(), key=lambda r: r.created_at)
        return {
            "status": "ok",
            "active_runs": len(manager.runs),
            "last_run_id": manager._last_run_id,
            "current_run": (
                {
                    "run_id": cur.run_id,
                    "run_name": cur.run_name,
                    "exp_name": cur.exp_name,
                }
                if cur
                else None
            ),
            "default_exp_name": manager.exp_name,
            "session_client_root": str(manager.session_client_root),
            "debug_mode": manager.debug_mode,
            "agent_backend": manager.agent_backend,
            "agent_implementation": manager.agent_implementation,
            "agent_vllm_url": manager.agent_vllm_url,
            "agent_openai_base_url": manager.agent_openai_base_url,
            "evaluator_vllm_url": manager.evaluator_vllm_url,
            "agent_model_id": manager.agent_model_id,
            "agent_llm": manager.agent_llm,
            "agent_llm_args": manager.agent_llm_args,
            "evaluator_model_id": manager.evaluator_model_id,
            "save_root": str(manager.save_root),
            "main_task_name": manager.main_task_name,
            "simulation_file_name": manager.simulation_file_name,
            "batch_save_path": str(manager.batch_save_path),
            "stack_ops_strict": manager.stack_ops_strict,
            "think_length_alpha": manager.think_length_alpha,
            "think_tokenizer_path": manager.think_tokenizer_path,
        }

    @app.get("/runs")
    async def list_runs() -> dict[str, Any]:
        async with manager.sessions_lock:
            items = []
            for rid, rs in manager.runs.items():
                n = sum(
                    1
                    for v in rs.sessions.values()
                    if v is not SESSION_ID_PLACEHOLDER
                )
                items.append(
                    {
                        "run_id": rs.run_id,
                        "run_name": rs.run_name,
                        "exp_name": rs.exp_name,
                        "session_count": n,
                        "created_at": rs.created_at,
                    }
                )
        return {"runs": items}

    @app.get("/run/current", response_model=RunNewResponse)
    async def run_current() -> RunNewResponse:
        rid = manager._last_run_id
        if rid not in manager.runs:
            if not manager.runs:
                raise HTTPException(
                    status_code=503,
                    detail="No active runs.",
                )
            rid = max(manager.runs.values(), key=lambda r: r.created_at).run_id
            manager._last_run_id = rid
        rs = manager.runs[rid]
        return RunNewResponse(
            run_id=rs.run_id,
            run_name=rs.run_name,
            exp_name=rs.exp_name,
        )

    @app.post("/run/new", response_model=RunNewResponse)
    async def run_new(req: RunNewRequest) -> RunNewResponse:
        return await manager.start_new_run(req)

    @app.post("/run/stop", response_model=RunStopResponse)
    async def run_stop(req: RunStopRequest) -> RunStopResponse:
        return await manager.stop_run(req)

    @app.post("/session/create", response_model=SessionCreateResponse)
    async def create_session(req: SessionCreateRequest) -> SessionCreateResponse:
        session_id = await manager.create_session(req)
        return SessionCreateResponse(session_id=session_id)

    # Preferred: run_id in path (supports concurrent runs with same session_id per run).
    @app.get(
        "/run/{run_id}/session/{session_id}/status",
        response_model=SessionStatusResponse,
    )
    async def get_status_scoped(run_id: str, session_id: str) -> SessionStatusResponse:
        return await manager.get_status(run_id, session_id)

    @app.get("/run/{run_id}/session/{session_id}/prompt", response_model=PromptResponse)
    async def get_prompt_scoped(run_id: str, session_id: str) -> PromptResponse:
        return await manager.get_prompt(run_id, session_id)

    @app.post(
        "/run/{run_id}/session/{session_id}/action/stack",
        response_model=StackActionResponse,
    )
    async def action_stack_scoped(
        run_id: str, session_id: str, req: StackActionRequest
    ) -> StackActionResponse:
        return await manager.action_stack(run_id, session_id, req)

    @app.post(
        "/run/{run_id}/session/{session_id}/action/nlg",
        response_model=NlgActionResponse,
    )
    async def action_nlg_scoped(
        run_id: str, session_id: str, req: NlgActionRequest
    ) -> NlgActionResponse:
        return await manager.action_nlg(run_id, session_id, req)

    @app.get("/run/{run_id}/session/{session_id}/history")
    async def get_history_scoped(run_id: str, session_id: str) -> dict[str, Any]:
        return await manager.get_history(run_id, session_id)

    @app.delete("/run/{run_id}/session/{session_id}")
    async def delete_session_scoped(run_id: str, session_id: str) -> dict[str, Any]:
        return await manager.delete_session(run_id, session_id)

    @app.get("/run/{run_id}/session/{session_id}/metrics")
    async def get_metrics_scoped(run_id: str, session_id: str) -> dict[str, Any]:
        return await manager.get_metrics(run_id, session_id)

    # Legacy: resolve session_id if it appears in exactly one run.
    @app.get("/session/{session_id}/status", response_model=SessionStatusResponse)
    async def get_status_legacy(session_id: str) -> SessionStatusResponse:
        rid = await manager.resolve_session_unique(session_id)
        return await manager.get_status(rid, session_id)

    @app.get("/session/{session_id}/prompt", response_model=PromptResponse)
    async def get_prompt_legacy(session_id: str) -> PromptResponse:
        rid = await manager.resolve_session_unique(session_id)
        return await manager.get_prompt(rid, session_id)

    @app.post("/session/{session_id}/action/stack", response_model=StackActionResponse)
    async def action_stack_legacy(
        session_id: str, req: StackActionRequest
    ) -> StackActionResponse:
        rid = await manager.resolve_session_unique(session_id)
        return await manager.action_stack(rid, session_id, req)

    @app.post("/session/{session_id}/action/nlg", response_model=NlgActionResponse)
    async def action_nlg_legacy(
        session_id: str, req: NlgActionRequest
    ) -> NlgActionResponse:
        rid = await manager.resolve_session_unique(session_id)
        return await manager.action_nlg(rid, session_id, req)

    @app.get("/session/{session_id}/history")
    async def get_history_legacy(session_id: str) -> dict[str, Any]:
        rid = await manager.resolve_session_unique(session_id)
        return await manager.get_history(rid, session_id)

    @app.delete("/session/{session_id}")
    async def delete_session_legacy(session_id: str) -> dict[str, Any]:
        rid = await manager.resolve_session_unique(session_id)
        return await manager.delete_session(rid, session_id)

    @app.get("/session/{session_id}/metrics")
    async def get_metrics_legacy(session_id: str) -> dict[str, Any]:
        rid = await manager.resolve_session_unique(session_id)
        return await manager.get_metrics(rid, session_id)

    return app


app = build_app()


def run(host: str = "127.0.0.1", port: int = 8010) -> None:
    uvicorn.run("src.tau2.session_manager.service:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    run()

