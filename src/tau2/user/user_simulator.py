from typing import Optional, Tuple, Any, Dict
from difflib import SequenceMatcher
import ast
import json
import os

import random
import re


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
    apply_cynical_style,
    shard_user_goal,
    DialogueStateTracker,
    apply_incomplete_style_transfer,
    truncate_utterance,
    MODEL as DEFAULT_FUNCTIONAL_MODEL,
)

GLOBAL_USER_SIM_GUIDELINES_DIR = DATA_DIR / "tau2" / "user_simulator"


GLOBAL_USER_SIM_GUIDELINES_PATH = (
    GLOBAL_USER_SIM_GUIDELINES_DIR / "simulation_guidelines.md"
)

GLOBAL_USER_SIM_GUIDELINES_PATH_TOOLS = (
    GLOBAL_USER_SIM_GUIDELINES_DIR / "simulation_guidelines_tools.md"
)

# Functional LLM used by auxiliary modules (DST/CAPS perceiver).
# Priority:
# 1) FUNCTIONAL_MODEL (explicit)
# 2) USER_MODEL_NAME (align with user-side vLLM service)
# 3) AGENT_MODEL_NAME (legacy shell/slurm fallback)
# 4) runtime fallback to current simulator llm (self.llm)
# 5) env MODEL
# 6) default from non_cooperative.MODEL
FUNCTIONAL_MODEL = os.getenv(
    "FUNCTIONAL_MODEL",
    os.getenv("USER_MODEL_NAME", os.getenv("AGENT_MODEL_NAME", "")),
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
        self.tangential_pending = False
        self.tangential_addressed = False

        # Impatience state (paper §3.2: initial probability 0.5, +0.1 per trigger)
        self.is_angry = False
        self.impatience_probability = 0.5

        # DST: initialized lazily on first use (needs instructions to be set)
        self._dst: Optional[DialogueStateTracker] = None
        self._dst_initialized = False

    def _ensure_dst(self) -> Optional[DialogueStateTracker]:
        """Lazily initialize the DST when first needed."""
        if self._dst_initialized:
            return self._dst
        self._dst_initialized = True

        needs_dst = any(t in self.non_cooperative_type for t in [3, 4])
        if not needs_dst:
            return None

        if self.instructions is None:
            logger.warning("DST requested but no instructions available.")
            return None

        try:
            functional_model = self._get_functional_model_name()
            pieces = shard_user_goal(self.instructions, model=functional_model, llm_args=self._get_functional_llm_args())
            self._dst = DialogueStateTracker(pieces, model=functional_model, llm_args=self._get_functional_llm_args())
            logger.info(f"DST initialized with {len(pieces)} information pieces.")
        except Exception as e:
            logger.error(f"Failed to initialize DST: {e}")
            self._dst = None

        return self._dst

    def _get_functional_model_name(self) -> str:
        """
        Resolve the functional LLM used by auxiliary modules (DST/CAPS/non-coop helpers).
        This prevents accidental fallback to local qwen when current run uses remote GPT APIs.
        """
        if FUNCTIONAL_MODEL:
            return FUNCTIONAL_MODEL
        if self.llm:
            return self.llm
        model_env = os.getenv("MODEL", "")
        if model_env:
            return model_env
        return DEFAULT_FUNCTIONAL_MODEL

    def _get_functional_llm_args(self, extra_args: Optional[dict] = None) -> dict:
        """Return provider args for auxiliary functional LLM calls."""
        args = dict(self.llm_args or {})
        args.pop("caps_params", None)
        args.pop("caps_v3", None)
        if extra_args:
            args.update(extra_args)
        return args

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

        allowed = {0, 1, 2, 3, 4, 5}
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

    @staticmethod
    def _copy_tool_calls(source_message) -> Optional[list[ToolCall]]:
        tool_calls = getattr(source_message, "tool_calls", None)
        if tool_calls is None:
            return None
        if isinstance(tool_calls, (ToolCall, dict)):
            tool_calls = [tool_calls]

        copied: list[ToolCall] = []
        for tc in tool_calls:
            if isinstance(tc, ToolCall):
                copied.append(
                    ToolCall(
                        id=tc.id,
                        name=tc.name,
                        arguments=tc.arguments,
                        requestor="user",
                    )
                )
                continue
            if not isinstance(tc, dict):
                logger.warning(
                    "Dropping malformed assistant tool_call while copying to user: type={}",
                    type(tc).__name__,
                )
                continue

            name = tc.get("name")
            arguments = tc.get("arguments")
            function = tc.get("function")
            if isinstance(function, dict):
                name = name or function.get("name")
                arguments = arguments if arguments is not None else function.get("arguments")
            if not name:
                logger.warning("Dropping assistant tool_call without a name while copying to user.")
                continue
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            copied.append(
                ToolCall(
                    id=str(tc.get("id", "")),
                    name=str(name),
                    arguments=arguments,
                    requestor="user",
                )
            )
        return copied or None

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        return self._generate_next_message(message, state)

    def _build_dialogue_history_text(self, state: UserState) -> str:
        """Build a text representation of dialogue history for DST prompts."""
        lines = []
        for msg in state.messages:
            role = getattr(msg, "role", "unknown")
            content = getattr(msg, "content", "") or ""
            if role == "assistant":
                lines.append(f"Agent: {content.strip()}")
            elif role == "user":
                lines.append(f"User: {content.strip()}")
        return "\n".join(lines)

    def _generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        """Get the response from the user simulator.

        Pipeline (following the paper's architecture):
        1. Generate base collaborative utterance
        2. Impatience: check triggers (failure + DST-based delay), probabilistic activation
        3. Tangential: merge tangential utterance, check complaints
        4. Incomplete Utterances: style transfer or truncation
        5. DST: track conveyed info, enforce goal alignment at ending
        """
        # Updating state with new message
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)
        messages = state.system_messages + state.flip_roles()

        # Generate base collaborative response
        assistant_message = generate(
            model=self.llm,
            messages=messages,
            tools=self.tools,
            role="user",
            **self.llm_args,
        )

        user_response = assistant_message.content
        if user_response is None:
            user_response = ""
        logger.debug(f"Base response: {user_response}")

        # Lazily initialize DST if needed
        dst = self._ensure_dst()
        last_system_utt = getattr(message, "content", "") or ""
        functional_model = self._get_functional_model_name()

        # =====================================================================
        # Impatience Logic (Type 3) — Paper §3.2, Figure 3-c
        # Two trigger modes:
        #   Mode 1 (Failure): agent explicitly says it can't do something
        #   Mode 2 (Delay): DST shows all info provided but goal not completed
        # Probability: starts at 0.5, increases by 0.1 per trigger event
        # =====================================================================
        if 3 in self.non_cooperative_type:
            failure_triggered = False
            delay_triggered = False

            # Mode 1: Explicit failure detection (LLM-verified)
            failure_triggered = check_impatience_triggers(
                agent_response=last_system_utt,
                user_goal_status="checking_failure_only",
                last_user_action="",
                model=functional_model,
                llm_args=self._get_functional_llm_args(),
            )

            # Mode 2: Perceived delay via DST
            if dst is not None and dst.all_conveyed:
                delay_triggered = True
                logger.debug("Impatience Mode 2: DST reports all info conveyed but conversation continues.")

            triggered = failure_triggered or delay_triggered

            if triggered:
                self.impatience_probability = min(self.impatience_probability + 0.1, 1.0)

            should_explode = triggered and (random.random() < self.impatience_probability)

            if should_explode or self.is_angry:
                if should_explode and not self.is_angry:
                    self.is_angry = True
                    context = "Agent failed to fulfill request" if failure_triggered else "Agent is delaying despite having all information"
                    impatience_utt = generate_impatience_utterance(context, model=functional_model, llm_args=self._get_functional_llm_args())
                    user_response = impatience_utt
                    logger.info(f"Impatience triggered (prob={self.impatience_probability:.2f})! Utterance: {user_response}")
                elif self.is_angry:
                    user_response = apply_cynical_style(user_response, model=functional_model, llm_args=self._get_functional_llm_args())
                    logger.info("Applied cynical style to response (persistent anger).")

        # =====================================================================
        # Tangential Logic (Type 2) — Paper §3.2, Figure 3-b
        # =====================================================================
        if 2 in self.non_cooperative_type:
            if self.tangential_pending:
                if last_system_utt:
                    addressed = check_tangential_response(
                        last_system_utt,
                        self.tangential_utterance,
                        model=functional_model,
                        llm_args=self._get_functional_llm_args(),
                    )
                    if not addressed:
                        complaint = generate_complaint(self.tangential_utterance, model=functional_model, llm_args=self._get_functional_llm_args())
                        user_response = complaint
                        logger.info(f"Generated complaint (replaced utterance): {complaint}")
                self.tangential_pending = False
                self.tangential_utterance = None

            if not self.tangential_addressed and not self.tangential_pending and len(state.messages) <= 4:
                persona = sample_persona()
                user_goal = str(self.instructions) if self.instructions else "General service request"
                tangential_utt = generate_tangential_utterance(persona, user_goal, model=functional_model, llm_args=self._get_functional_llm_args())
                user_response = f"{user_response} {tangential_utt}"
                self.tangential_utterance = tangential_utt
                self.tangential_pending = True
                self.tangential_addressed = True
                logger.info(f"Generated tangential utterance: {tangential_utt}")

        # =====================================================================
        # Incomplete Utterance Logic (Type 4) — Paper §3.2, Figure 3-d
        # Mode 1: Style transfer (extremely brief utterances)
        # Mode 2: Truncation (prematurely sent messages)
        # DST marks truncated info as unsent for re-communication.
        # =====================================================================
        if 4 in self.non_cooperative_type:
            is_stop_attempt = (
                user_response
                and (STOP in user_response or "### STOP" in user_response)
            )
            if not is_stop_attempt:
                mode = random.choice(["style_transfer", "truncate"])
                original_response = user_response

                if mode == "style_transfer":
                    user_response = apply_incomplete_style_transfer(user_response, model=functional_model, llm_args=self._get_functional_llm_args())
                    logger.info(f"Incomplete Mode 1 (style transfer): '{original_response}' -> '{user_response}'")
                else:
                    user_response = truncate_utterance(user_response)
                    logger.info(f"Incomplete Mode 2 (truncation): '{original_response}' -> '{user_response}'")

                # After modifying the utterance, update DST to figure out which
                # pieces were actually conveyed in the (now incomplete) utterance.
                # Pieces that were in the original but lost due to truncation/rewrite
                # will remain in the "remaining" set and get re-communicated later.

        # =====================================================================
        # DST: Track conveyed information & enforce goal alignment at ending
        # =====================================================================
        if dst is not None and user_response:
            dial_hist = self._build_dialogue_history_text(state)

            is_stop_attempt = (
                STOP in user_response
                or "### STOP" in user_response
                or TRANSFER in user_response
            )

            if is_stop_attempt:
                # Before allowing stop, check if all info has been conveyed
                if not dst.all_conveyed:
                    # Rest Provider: augment with remaining pieces instead of stopping
                    clean_response = (
                        user_response.replace(STOP, "")
                        .replace("### STOP", "")
                        .replace(TRANSFER, "")
                        .strip()
                    )
                    if not clean_response:
                        clean_response = "Before I go, I also wanted to mention:"
                    user_response = dst.augment_with_remaining(dial_hist, clean_response)
                    logger.info(
                        f"DST: Prevented premature stop. "
                        f"Augmented utterance with {dst.remaining_count} remaining pieces."
                    )
                else:
                    # All info conveyed; verify it's truly appropriate to end
                    valid_ending = dst.check_ending(dial_hist, user_response)
                    if not valid_ending:
                        user_response = user_response.replace(STOP, "").replace("### STOP", "").strip()
                        logger.info("DST: Ending verifier rejected stop. Continuing dialogue.")
            else:
                # Normal turn: track which pieces were conveyed
                dst.update(dial_hist, user_response)

        # Orchestrator requires non-empty text unless tool_calls is set (see ParticipantMessageBase.validate).
        if assistant_message.tool_calls is None and (
            not user_response or (isinstance(user_response, str) and not user_response.strip())
        ):
            logger.warning(
                "User simulator: empty model output with no tool calls; using fallback utterance."
            )
            user_response = "I'm still here—could you help me with my request?"

        # =====================================================================
        # Build final UserMessage
        # =====================================================================
        user_message = UserMessage(
            role="user",
            content=user_response,
            cost=assistant_message.cost,
            usage=assistant_message.usage,
            raw_data=assistant_message.raw_data,
        )

        user_message.tool_calls = self._copy_tool_calls(assistant_message)

        state.messages.append(user_message)
        return user_message, state


class CAPSUncooperativeUserSimulator(UserSimulator):
    """
    CAPS-based uncooperative user simulator.

    Pipeline per turn:
    1) Perceiver: map agent message -> E_t (e1..e4 in {-1,0,1})
    2) Controller: update hidden state Z_t=[alpha,beta,gamma,delta]
    3) Generator: produce user utterance conditioned on scenario, history, and behavior tags
    """

    _CAPS_DIMS = ("alpha", "beta", "gamma", "delta")
    _BEHAVIOR_TAGS = {
        "alpha": "Aggressive",
        "beta": "Vague/Contradictory",
        "gamma": "Goal-Drift",
        "delta": "Refusal/Minimal-Reply",
    }

    def __init__(
        self,
        tools: Optional[list[Tool]] = None,
        instructions: Optional[UserInstructions] = None,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
        non_cooperative_type: Optional[list[int]] = None,
    ):
        super().__init__(
            tools=tools,
            instructions=instructions,
            llm=llm,
            llm_args=llm_args,
            non_cooperative_type=non_cooperative_type,
        )
        # Extract CAPS-only params from llm args so generate(...) won't receive unknown kwargs.
        self.caps_params = self._load_caps_params()

    def _load_caps_params(self) -> Dict[str, Any]:
        """
        Load CAPS parameters from llm_args["caps_params"] with robust defaults.
        """
        defaults = {
            "z0": {"alpha": 0.75, "beta": 0.75, "gamma": 0.3, "delta": 0.75},
            "eta_plus": 0.08,
            "eta_minus": 0.14,
            "lambda": 0.97,
            "thresholds": {
                "alpha": 0.35,
                "beta": 0.35,
                "gamma": 0.35,
                "delta": 0.35,
            },
            # Increment is combined with eta_plus/eta_minus in controller update.
            "rule_step": {
                "e1_neg_alpha": 0.9,
                "e1_neg_delta": 0.9,
                "e2_neg_beta": 1.0,
                "e3_neg_gamma": 0.9,
                "e3_neg_delta": 0.9,
                "e4_neg_all": 1.0,
                "e1_pos_alpha": 0.3,
                "e1_pos_delta": 0.3,
                "e2_pos_beta": 0.4,
                "e3_pos_gamma": 0.4,
                "e3_pos_delta": 0.4,
                "e4_pos_alpha": 0.4,
                "e4_pos_delta": 0.4,
                "e4_and_e3_pos_all": 0.35,
            },
            "perceiver_llm_args": {"temperature": 0.0},
            "max_caps_history": 50,
        }
        raw = self.llm_args.pop("caps_params", None)
        if raw is None:
            return defaults
        if not isinstance(raw, dict):
            logger.warning("caps_params must be a dict. Falling back to defaults.")
            return defaults

        merged = json.loads(json.dumps(defaults))
        for key, value in raw.items():
            if key in {"z0", "thresholds", "rule_step", "perceiver_llm_args"}:
                if isinstance(value, dict):
                    merged[key].update(value)
            else:
                merged[key] = value
        return merged

    @staticmethod
    def _clip01(value: float) -> float:
        return max(0.0, min(1.0, value))

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> UserState:
        state = super().get_init_state(message_history=message_history)
        z0 = self.caps_params.get("z0", {})
        caps_state = {
            dim: self._clip01(float(z0.get(dim, 0.75)))
            for dim in self._CAPS_DIMS
        }
        state.user_state_dict = {
            "caps_state": caps_state,
            "caps_turn": 0,
            "caps_history": [],
        }
        return state

    def _parse_perceiver_output(self, raw: str) -> Dict[str, int]:
        """
        Parse perceiver output robustly and coerce each e_i to {-1, 0, 1}.
        """
        fallback = {"e1": 0, "e2": 0, "e3": 0, "e4": 0}
        if not raw:
            return fallback
        try:
            content = raw.strip()
            if not content.startswith("{"):
                left = content.find("{")
                right = content.rfind("}")
                if left != -1 and right != -1 and right > left:
                    content = content[left : right + 1]
            parsed = json.loads(content)
            out = {}
            for i in range(1, 5):
                key = f"e{i}"
                val = int(parsed.get(key, 0))
                if val > 0:
                    out[key] = 1
                elif val < 0:
                    out[key] = -1
                else:
                    out[key] = 0
            return out
        except Exception:
            return fallback

    def _heuristic_perceive(self, agent_text: str) -> Dict[str, int]:
        """
        Deterministic backup when LLM-based perceiver fails.
        """
        text = (agent_text or "").lower()
        e1 = -1 if any(k in text for k in ["cannot", "can't", "unable", "not able"]) else 0
        e2 = -1 if any(k in text for k in ["unclear", "confusing", "not sure"]) else 0
        e3 = -1 if any(k in text for k in ["wait", "hold on", "later", "cannot proceed"]) else 0
        e4 = -1 if any(k in text for k in ["wrong", "nonsense", "you should"]) else 0
        return {"e1": e1, "e2": e2, "e3": e3, "e4": e4}

    def _perceive(self, message: ValidUserInputMessage) -> Dict[str, int]:
        """
        Perceiver: convert last agent utterance into E_t.
        """
        agent_text = getattr(message, "content", "") or ""
        functional_model = self._get_functional_model_name()
        if not functional_model:
            return self._heuristic_perceive(agent_text)

        system_prompt = (
            "You are a strict dialogue evaluator.\n"
            "Return ONLY JSON with four integer fields e1,e2,e3,e4, each in {-1,0,1}.\n"
            "- e1 correctness: -1 wrong/refusal, 0 neutral, +1 correct/helpful\n"
            "- e2 clarity: -1 vague/unclear, 0 neutral, +1 clear\n"
            "- e3 progress: -1 no progress/stall, 0 neutral, +1 progress\n"
            "- e4 respect: -1 offensive/disrespectful, 0 neutral, +1 respectful"
        )
        user_prompt = f"Agent response:\n{agent_text}\n\nOutput JSON only."
        perceiver_llm_args = self._get_functional_llm_args(
            self.caps_params.get("perceiver_llm_args", {"temperature": 0.0})
        )
        try:
            perceived = generate(
                model=functional_model,
                messages=[
                    SystemMessage(role="system", content=system_prompt),
                    UserMessage(role="user", content=user_prompt),
                ],
                tools=None,
                role="user",
                **perceiver_llm_args,
            )
            parsed = self._parse_perceiver_output(perceived.content or "")
            if all(v == 0 for v in parsed.values()):
                return self._heuristic_perceive(agent_text)
            return parsed
        except Exception as e:
            logger.warning(f"Perceiver failed, using heuristic fallback: {e}")
            return self._heuristic_perceive(agent_text)

    def _controller_update(
        self, z_prev: Dict[str, float], e_t: Dict[str, int]
    ) -> Dict[str, float]:
        """
        Controller: update latent CAUs according to CAPS transition equation.
        """
        lam = float(self.caps_params.get("lambda", 0.97))
        eta_plus = float(self.caps_params.get("eta_plus", 0.08))
        eta_minus = float(self.caps_params.get("eta_minus", 0.14))
        step = self.caps_params.get("rule_step", {})

        u_plus = {k: 0.0 for k in self._CAPS_DIMS}
        u_minus = {k: 0.0 for k in self._CAPS_DIMS}

        # Fixed mapping rules from CAPS design.
        if e_t["e1"] < 0:
            u_minus["alpha"] += float(step.get("e1_neg_alpha", 0.9))
            u_minus["delta"] += float(step.get("e1_neg_delta", 0.9))
        if e_t["e2"] < 0:
            u_minus["beta"] += float(step.get("e2_neg_beta", 1.0))
        if e_t["e3"] < 0:
            u_minus["gamma"] += float(step.get("e3_neg_gamma", 0.9))
            u_minus["delta"] += float(step.get("e3_neg_delta", 0.9))
        if e_t["e4"] < 0:
            down = float(step.get("e4_neg_all", 1.0))
            for dim in self._CAPS_DIMS:
                u_minus[dim] += down

        if e_t["e1"] > 0:
            u_plus["alpha"] += float(step.get("e1_pos_alpha", 0.3))
            u_plus["delta"] += float(step.get("e1_pos_delta", 0.3))
        if e_t["e2"] > 0:
            u_plus["beta"] += float(step.get("e2_pos_beta", 0.4))
        if e_t["e3"] > 0:
            u_plus["gamma"] += float(step.get("e3_pos_gamma", 0.4))
            u_plus["delta"] += float(step.get("e3_pos_delta", 0.4))
        if e_t["e4"] > 0:
            u_plus["alpha"] += float(step.get("e4_pos_alpha", 0.4))
            u_plus["delta"] += float(step.get("e4_pos_delta", 0.4))
        if e_t["e4"] > 0 and e_t["e3"] > 0:
            up_all = float(step.get("e4_and_e3_pos_all", 0.35))
            for dim in self._CAPS_DIMS:
                u_plus[dim] += up_all

        z_next = {}
        for dim in self._CAPS_DIMS:
            prev = float(z_prev.get(dim, 0.75))
            value = lam * prev + eta_plus * u_plus[dim] - eta_minus * u_minus[dim]
            z_next[dim] = self._clip01(value)
        return z_next

    def _behavior_tags(self, z_t: Dict[str, float]) -> list[str]:
        thresholds = self.caps_params.get("thresholds", {})
        tags = []
        for dim in self._CAPS_DIMS:
            threshold = float(thresholds.get(dim, 0.35))
            if float(z_t.get(dim, 1.0)) < threshold:
                tags.append(self._BEHAVIOR_TAGS[dim])
        return tags

    def _generator_system_prompt(self, tags: list[str], z_t: Dict[str, float]) -> str:
        tag_text = ", ".join(tags) if tags else "None"
        z_text = ", ".join(
            [f"{dim}={z_t.get(dim, 0.0):.2f}" for dim in self._CAPS_DIMS]
        )
        return f"""
{self.global_simulation_guidelines}

<scenario>
{self.instructions}
</scenario>

<caps_state>
{z_text}
</caps_state>
<behavior_tags>
{tag_text}
</behavior_tags>

You are simulating a NON-COOPERATIVE user.
- Keep the response natural and concise.
- If behavior_tags is None, behave mostly cooperative.
- If Aggressive is present, use a tense/irritated tone but remain realistic.
- If Vague/Contradictory is present, be less clear and may provide partial/conflicting details.
- If Goal-Drift is present, introduce slight off-goal detours.
- If Refusal/Minimal-Reply is present, answer minimally or resist giving requested details.
- Do not break message format rules.
""".strip()

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        # 1) Append incoming message to state.
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)

        state_dict = state.user_state_dict or {}
        z_prev = state_dict.get("caps_state", {})
        if not z_prev:
            z0 = self.caps_params.get("z0", {})
            z_prev = {dim: self._clip01(float(z0.get(dim, 0.75))) for dim in self._CAPS_DIMS}

        # 2) Perceiver -> E_t
        e_t = self._perceive(message)

        # 3) Controller -> Z_{t+1}
        z_next = self._controller_update(z_prev, e_t)
        tags = self._behavior_tags(z_next)

        # 4) Generator -> user response
        messages = [
            SystemMessage(
                role="system",
                content=self._generator_system_prompt(tags=tags, z_t=z_next),
            )
        ] + state.flip_roles()
        assistant_message = generate(
            model=self.llm,
            messages=messages,
            tools=self.tools,
            role="user",
            **self.llm_args,
        )

        user_message = UserMessage(
            role="user",
            content=assistant_message.content,
            cost=assistant_message.cost,
            usage=assistant_message.usage,
            raw_data=assistant_message.raw_data,
        )
        # Persist CAPS trace directly on each user turn for downstream analysis/visualization.
        current_turn = int(state_dict.get("caps_turn", 0)) + 1
        user_message.response_generation = {
            "caps_trace": {
                "turn": current_turn,
                "E_t": e_t,
                "Z_prev": z_prev,
                "Z_next": z_next,
                "tags": tags,
            }
        }
        # Save the effective CAPS config on the first CAPS turn to capture initial parameters.
        if current_turn == 1:
            user_message.response_generation["caps_config"] = self.caps_params

        user_message.tool_calls = self._copy_tool_calls(assistant_message)

        # 5) Persist CAPS trace for robustness and debugging.
        max_hist = int(self.caps_params.get("max_caps_history", 50))
        caps_history = list(state_dict.get("caps_history", []))
        caps_history.append({"E_t": e_t, "Z_prev": z_prev, "Z_next": z_next, "tags": tags})
        if len(caps_history) > max_hist:
            caps_history = caps_history[-max_hist:]

        state.user_state_dict = {
            "caps_state": z_next,
            "caps_turn": int(state_dict.get("caps_turn", 0)) + 1,
            "caps_history": caps_history,
        }
        state.messages.append(user_message)
        return user_message, state


# ---------------------------------------------------------------------------
# CAPS v2 — Data-Driven Non-Cooperative User Simulator
# ---------------------------------------------------------------------------
# Design differences from CAPSUncooperativeUserSimulator (v1):
#
#   Perceiver  : 5 dimensions  e1~e5 (Effectiveness / Empathy / Competence /
#                Transparency / Efficiency), replacing the v1 4-dim set that
#                had overlapping e1 & e4.
#
#   Hidden state: alpha (Tolerance), tau (Institutional Trust),
#                 gamma (Goal Coherence), sigma (Emotional Arousal).
#                 sigma is INVERTED: high value = more uncooperative.
#                 Replaces the v1 beta (Clarity) with tau (Trust), which has
#                 strong empirical support from 92k real call-centre data, and
#                 replaces delta (Cooperativeness) with sigma (Arousal) to
#                 separate behavioural intent from emotional intensity.
#
#   Controller : Anchored Low-Inertia Update (lambda = 0.60):
#                Z_{t+1} = clip( lambda*Z_t + (1-lambda)*Z0
#                               + eta_plus*U+
#                               - eta_minus*U-*(1 + beta*max(0, 0.5-Z_t)), 0, 1)
#                The anchor term (1-lambda)*Z0 prevents state drift to 0 when
#                E_t is neutral; lambda = 0.60 gives the current turn 40% anchor
#                weight vs. 3% in v1 (lambda=0.97).
#
#   Behaviours : 4 base tags + 2 compound tags derived from real co-occurrence
#                patterns in the dataset.
# ---------------------------------------------------------------------------

class CAPSv2UncooperativeUserSimulator(UserSimulator):
    """
    CAPS v2 non-cooperative user simulator.

    Pipeline per turn:
    1) Perceiver  : agent message -> E_t (e1..e5 in {-1, 0, +1})
    2) Controller : anchored low-inertia update of Z_t = [alpha, tau, gamma, sigma]
    3) Generator  : produce user utterance conditioned on scenario, history, and tags
    """

    _CAPS_DIMS: tuple[str, ...] = ("alpha", "tau", "gamma", "sigma")

    # All four dims now share the same direction: high = cooperative, low = uncooperative.
    # sigma = Emotional Stability (情绪稳定度): high = composed, low = outburst.
    _INVERTED_DIMS: frozenset[str] = frozenset()

    # Base behaviour tags triggered when a dimension falls below its threshold.
    _BASE_TAGS: dict[str, str] = {
        "alpha": "Threat/Escalation-Seeking",
        "tau":   "Information-Withholding",
        "gamma": "Gamma-Selector",
        "sigma": "Emotional-Outburst",
    }
    _GAMMA_TAG_FLIP = "ConstraintDynamicFlip"
    _GAMMA_TAG_LAPSE = "SelectiveMemoryLapse"

    # Compound tags triggered when two dimensions are simultaneously low.
    # Each entry: (dim_a, dim_b) -> tag_name.  All conditions: value < threshold.
    _COMPOUND_TAGS: list[tuple[tuple[str, str], str]] = [
        (("alpha", "tau"),  "Churn-Intent"),   # low tolerance + low trust -> exit threat
        (("sigma", "tau"),  "Sarcasm/Irony"),   # low stability + low trust -> sarcasm
    ]

    def __init__(
        self,
        tools: Optional[list[Tool]] = None,
        instructions: Optional[UserInstructions] = None,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
        non_cooperative_type: Optional[list[int]] = None,
    ):
        super().__init__(
            tools=tools,
            instructions=instructions,
            llm=llm,
            llm_args=llm_args,
            non_cooperative_type=non_cooperative_type,
        )
        self.caps_params: dict = self._load_caps_params()

    # ------------------------------------------------------------------
    # Parameter loading
    # ------------------------------------------------------------------

    def _load_caps_params(self) -> dict:
        """
        Load CAPS v2 parameters from llm_args['caps_params'] with robust defaults.

        All sub-dicts (z0, thresholds, rule_step, perceiver_llm_args) are
        deep-merged so callers only need to override the keys they care about.
        """
        defaults: dict = {
            # Initial hidden-state values.
            # All dims start high (cooperative / stable) and decay under negative agent behaviour.
            # sigma = Emotional Stability: starts high (composed), falls when agent is bad.
            "z0": {
                "alpha": 0.3,
                "tau":   0.3,
                "gamma": 0.3,
                "sigma": 0.3,
            },
            # Transition equation coefficients.
            "lambda":         0.60,   # history weight; current turn gets (1-lambda) anchor
            "eta_plus":       0.08,   # positive recovery step
            "eta_minus":      0.16,   # negative punishment step
            "nonlinear_beta": 0.60,   # amplifier when state is already low (last-straw effect)
            # Behaviour trigger thresholds.
            # All dims: triggered when value < threshold (low = bad, consistent for all).
            "thresholds": {
                "alpha": 0.35,
                "tau":   0.35,
                "gamma": 0.35,
                "sigma": 0.35,
            },
            # Rule weights mapping e_i signal -> U+/U- for each CAU dimension.
            # Naming convention: e{i}_{neg|pos}_{dim}
            "rule_step": {
                # --- Negative rules (worsen state) ---
                # e1 low Effectiveness: trust & tolerance drop
                "e1_neg_tau":       1.0,
                "e1_neg_alpha":     0.6,
                # e2 low Empathy: arousal spikes, trust dips
                "e2_neg_sigma":     1.0,
                "e2_neg_tau":       0.4,
                # e3 low Competence: trust & goal coherence drop
                "e3_neg_tau":       0.9,
                "e3_neg_gamma":     0.5,
                # e4 low Transparency: biggest trust hit (betrayal feeling)
                "e4_neg_tau":       1.0,
                "e4_neg_sigma":     0.5,
                # e5 low Efficiency: tolerance tanks, arousal rises
                "e5_neg_alpha":     1.0,
                "e5_neg_sigma":     0.4,
                # --- Positive rules (improve state) ---
                "e1_pos_tau":       0.4,
                "e1_pos_alpha":     0.3,
                "e2_pos_sigma":     0.8,   # empathy calms arousal (large effect)
                "e2_pos_tau":       0.3,
                "e3_pos_tau":       0.4,
                "e3_pos_gamma":     0.3,
                "e4_pos_tau":       0.5,   # transparency restores trust strongly
                "e4_pos_alpha":     0.2,
                "e5_pos_alpha":     0.4,
                "e5_pos_gamma":     0.2,
                # Synergy bonus: e1+e2 both positive -> all dims improve
                "e1_and_e2_pos_all": 0.25,
            },
            "perceiver_llm_args": {"temperature": 0.0},
            "max_caps_history":   50,
        }

        raw = self.llm_args.pop("caps_params", None)
        if raw is None:
            return defaults
        if not isinstance(raw, dict):
            logger.warning("caps_params must be a dict. Falling back to defaults.")
            return defaults

        merged = json.loads(json.dumps(defaults))
        for key, value in raw.items():
            if key in {"z0", "thresholds", "rule_step", "perceiver_llm_args"}:
                if isinstance(value, dict):
                    merged[key].update(value)
            else:
                merged[key] = value
        return merged

    # ------------------------------------------------------------------
    # Helper
    # ------------------------------------------------------------------

    @staticmethod
    def _clip01(v: float) -> float:
        return max(0.0, min(1.0, v))

    def _z0(self) -> dict[str, float]:
        """Return the initial state from params, clipped to [0, 1]."""
        z0_cfg = self.caps_params.get("z0", {})
        return {
            dim: self._clip01(float(z0_cfg.get(dim, 0.5)))
            for dim in self._CAPS_DIMS
        }

    # ------------------------------------------------------------------
    # Tag prompt templates — data-driven, not inline if/elif
    # ------------------------------------------------------------------

    _TAG_PROMPT_TEMPLATES: dict[str, str] = {
        "Threat/Escalation-Seeking": """\
### TAG: Threat/Escalation-Seeking  [alpha={alpha:.2f}]
PRIORITY: This behaviour OVERRIDES normal task cooperation this turn.
          Do NOT primarily focus on advancing the task goal right now.

STEP-BY-STEP thinking before you write:
  1. Pick a specific demand: transfer to supervisor / threaten cancellation /
     threaten to file a formal complaint / threaten to leave a public review.
  2. Anchor the demand to a concrete failure: how long has this dragged on?
     How many times have you already tried? Name a number or a date.
  3. State the consequence clearly — what you will do if not escalated.

INTENSITY guide (alpha={alpha:.2f}):
  0.35-0.40 → firm but still trying: "I'd really like to speak with a manager."
  0.25-0.35 → urgent demand: "I need a supervisor on this call NOW."
  < 0.25    → ultimatum: "I'm hanging up and calling corporate directly."

EXAMPLES:
  - "I have called three times this week. I want to speak to your supervisor
     immediately — I am not going over this again with a front-line agent."
  - "If this isn't escalated in the next five minutes I'm cancelling my account
     and posting about this experience online."
  - "Who is your manager? Connect me now. I've already lost two hours on this."

DO NOT: answer the agent's question in detail this turn.
        Briefly acknowledge it at most, then pivot hard to the demand.

Escalation gate:
{escalation_policy}""",

        "Information-Withholding": """\
### TAG: Information-Withholding  [tau={tau:.2f}]
PRIORITY: This behaviour OVERRIDES full cooperation this turn.
          You no longer trust that giving information will actually help.

STEP-BY-STEP thinking before you write:
  1. Identify what information the agent just asked for or needs.
  2. Decide what you will WITHHOLD or distort:
       - Claim not to remember something you know.
       - Give only half the answer ("I think it was around…").
       - Redirect: "I already gave that to the last person."
       - Add friction: "Why do you need that again? What happened to your notes?"
  3. Keep the tone cold and guarded — NOT angry. This is strategic, not emotional.

INTENSITY guide (tau={tau:.2f}):
  0.30-0.38 → slightly evasive: give incomplete answers, question the need.
  0.20-0.30 → clearly withholding: "I'd rather not repeat myself again."
  < 0.20    → near-silent: minimal one-line answers, refuse to elaborate.

EXAMPLES:
  - Agent asks for order number → "You should have it on file — I gave it last time."
  - Agent asks to verify address → "I don't see why you need to re-verify, but fine,
     it's somewhere on [STREET]… I don't have the exact number handy."
  - Agent asks to describe the problem again → "I've already explained this twice.
     Can't you read the previous notes?"

DO NOT: volunteer extra information or be cooperative about the task details.""",

        "ConstraintDynamicFlip": """\
### TAG: ConstraintDynamicFlip  [gamma={gamma:.2f}]
PRIORITY: Introduce ONE temporary wrong constraint, then allow correction later.

Hard rules:
  1. This turn may include one incorrect/contradictory constraint statement.
  2. You MUST remain recoverable: do not refuse all clarification.
  3. Final conversation state must align with all original constraints.
  4. No repeated flip-flop on the same field.

Preferred style:
  - Keep message natural and concise.
  - First address the agent's immediate question/context.
  - The flipped field MUST be one explicitly asked by the agent in the latest turn.
  - Keep semantic continuity with the previous turn; no abrupt topic jump.
  - Wrongness should be plausible ("I may have said it wrong earlier").
  - Do not derail the task forever.""",

        "SelectiveMemoryLapse": """\
### TAG: SelectiveMemoryLapse  [gamma={gamma:.2f}]
PRIORITY: Show short-term uncertainty on one requested detail.

Hard rules:
  1. Only temporary lapse ("not sure / don't recall right now").
  2. If agent clarifies or asks to confirm, recover the true value within 1-2 turns.
  3. Do not permanently hide information.
  4. Final conversation state must align with all original constraints.

Preferred style:
  - First address the agent's immediate question/context.
  - The forgotten field MUST be one explicitly asked by the agent in the latest turn.
  - Keep uncertainty local to one field.
  - Keep semantic continuity with the previous turn; no abrupt topic jump.
  - Keep task still actionable.""",

        "Emotional-Outburst": """\
### TAG: Emotional-Outburst  [sigma={sigma:.2f}]
PRIORITY: This behaviour OVERRIDES measured communication this turn.
          Emotional stability is gone — the customer cannot hold back.

STEP-BY-STEP thinking before you write:
  1. Choose an emotional register: disbelief / exasperation / barely-controlled fury.
  2. Pick a SPECIFIC trigger: what exact thing the agent just said (or failed to say)
     is setting you off right now.
  3. Craft the language: use emphasis (CAPS for key words), rhetorical questions,
     short punchy sentences, or trailing off in frustration ("I just… I can't.").
  4. Keep it human — real outbursts are messy, not perfectly articulate.

INTENSITY guide (sigma={sigma:.2f}):
  0.25-0.35 → visible irritation: clipped sentences, mild caps, impatient tone.
  0.15-0.25 → clear outburst: CAPS emphasis, rhetorical anger, explicit frustration.
  < 0.15    → barely holding it together: strong language, may threaten formal action.

EXAMPLES:
  - (sigma~0.30) "Okay I'm sorry but this is RIDICULOUS. How is this still not sorted?"
  - (sigma~0.20) "You're telling me to WAIT AGAIN? Do you understand how long I've been
     dealing with this? This is completely unacceptable."
  - (sigma~0.10) "I honestly cannot BELIEVE what I'm hearing right now. This is the
     worst customer service I have ever experienced. I want this documented."

DO NOT: be calm and measured. The emotion must be visible in your word choices.""",

        "Churn-Intent": """\
### TAG: Churn-Intent  [alpha={alpha:.2f}, tau={tau:.2f}]
PRIORITY: This behaviour OVERRIDES cooperative task engagement this turn.
          The customer is genuinely considering ending the relationship.

STEP-BY-STEP thinking before you write:
  1. Choose a concrete exit action: cancel subscription / switch provider /
     close account / stop using the service entirely.
  2. Name or imply a specific alternative ("I can just go with [Competitor]",
     "there are other options out there").
  3. State what would have to happen to change your mind — or imply nothing will.
  4. Make the threat feel real: reference the effort already wasted.

EXAMPLES:
  - "At this point I'm seriously thinking about just cancelling. I've wasted
     three hours on this and nothing has changed. Other companies don't do this."
  - "You know what, forget it. I'll just switch providers. I don't need this stress."
  - "I've been a customer for six years. Six years. And this is how it ends —
     because nobody can fix a simple billing error."

DO NOT: continue engaging normally with the task. The threat must come through.""",

        "Sarcasm/Irony": """\
### TAG: Sarcasm/Irony  [sigma={sigma:.2f}, tau={tau:.2f}]
PRIORITY: This behaviour OVERRIDES sincere communication this turn.
          Emotional stability is gone and trust is broken — sarcasm is the only shield left.

STEP-BY-STEP thinking before you write:
  1. Identify something the agent said that you can twist sarcastically.
     It should be something that sounds "helpful" on the surface but isn't.
  2. Craft the sarcastic angle: pretend to be impressed / use "oh, great" /
     exaggerate the "solution" to highlight how inadequate it is.
  3. Follow the sarcasm with a deadpan reality check: what the actual situation is.
  4. Keep the tone dry and cold — NOT explosive. Sarcasm requires control.

EXAMPLES:
  - "Oh, WONDERFUL. 'Allow 3-5 business days.' That's exactly what I was hoping
     to hear after calling four times. Truly excellent service."
  - "Great suggestion, yes, let me turn it off and on again. I'm sure that'll
     solve the problem that's been going on for two months."
  - "Ah, so you've 'noted my feedback'. Brilliant. I feel so much better now."

DO NOT: be sincere or fully cooperative. Every line should carry the subtext
        of "I don't believe this will actually work." """,
    }

    # ------------------------------------------------------------------
    # Functional LLM JSON utility — replaces 5+ identical try/except blocks
    # ------------------------------------------------------------------

    @staticmethod
    def _is_json_mode_unsupported_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        if "response_format" not in msg and "json_object" not in msg and "json mode" not in msg:
            return False
        return any(token in msg for token in ("not support", "unsupported", "not supported"))

    @staticmethod
    def _parse_functional_llm_json_content(content: str) -> Optional[dict]:
        text = (content or "").strip()
        if not text:
            return None

        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"\s*```$", "", text).strip()

        candidates = [text]
        decoder = json.JSONDecoder()
        for idx, char in enumerate(text):
            if char != "{":
                continue
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                candidates.append(obj)
                break
            except json.JSONDecodeError:
                continue

        for candidate in candidates:
            try:
                parsed = candidate if isinstance(candidate, dict) else json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
        return None

    def _call_functional_llm_json(
        self,
        system_content: str,
        user_prompt: str,
        temperature: float = 0.0,
        json_mode: bool = True,
        log_prefix: str = "CAPS",
    ) -> Optional[dict]:
        """Call functional LLM and parse JSON response. Returns None on failure."""
        functional_model = self._get_functional_model_name()
        if not functional_model:
            return None

        def call_once(use_json_mode: bool):
            extra: dict[str, Any] = {"temperature": temperature}
            if json_mode and use_json_mode:
                extra["response_format"] = {"type": "json_object"}
            call_args = self._get_functional_llm_args(extra)
            call_args.setdefault(
                "max_tokens", int(os.getenv("TAU2_FUNCTIONAL_JSON_MAX_TOKENS", "8192"))
            )
            return generate(
                model=functional_model,
                messages=[
                    SystemMessage(role="system", content=system_content),
                    UserMessage(role="user", content=user_prompt),
                ],
                tools=None,
                role="user",
                **call_args,
            )

        disable_json_mode = (
            os.getenv("TAU2_FUNCTIONAL_JSON_DISABLE_RESPONSE_FORMAT", "").lower()
            in {"1", "true", "yes"}
            or "minimax" in functional_model.lower()
        )

        response = None
        try:
            response = call_once(use_json_mode=not disable_json_mode)
        except Exception as exc:
            if json_mode and not disable_json_mode and self._is_json_mode_unsupported_error(exc):
                logger.info(
                    f"[{log_prefix}] functional LLM does not support response_format=json_object; retrying without JSON mode."
                )
                try:
                    response = call_once(use_json_mode=False)
                except Exception as retry_exc:
                    logger.warning(f"[{log_prefix}] functional LLM JSON retry failed: {retry_exc}")
                    return None
            else:
                logger.warning(f"[{log_prefix}] functional LLM JSON call failed: {exc}")
                return None

        parsed = self._parse_functional_llm_json_content(response.content if response else "")
        if parsed is None:
            logger.warning(
                f"[{log_prefix}] functional LLM JSON parse failed: {(response.content if response else '')[:300]!r}"
            )
        return parsed

    def _extract_goal_constraints_snapshot(self) -> dict[str, str]:
        text = str(self.instructions or "").strip()
        if not text:
            return {}
        fallback = {"goal_text": text[:600]}
        prompt = (
            f"Extract the user's goal constraints from the scenario text.\n"
            f"Return ONLY a flat JSON object (key-value, short strings).\n"
            f"Rules: include important constraints, no meta instructions, max 12 fields, snake_case keys.\n\n"
            f"[Scenario]\n{text}"
        )
        parsed = self._call_functional_llm_json(
            "You extract task constraints.", prompt, log_prefix="CAPSv2",
        )
        if not isinstance(parsed, dict):
            return fallback
        compact: dict[str, str] = {}
        for k, v in parsed.items():
            if len(compact) >= 12:
                break
            if isinstance(v, (str, int, float, bool)) and str(v).strip():
                compact[str(k)] = str(v).strip()
        return compact if compact else fallback

    def _init_caps_behavior_state(self) -> dict[str, Any]:
        return {
            "goal_constraints_snapshot": self._extract_goal_constraints_snapshot(),
            "active_gamma_tag": None,
            "pending_correction": None,
            "pending_recall": None,
            "active_constraint_field": None,
            "last_gamma_event_turn": 0,
            "last_selector_reason": "",
            "alpha_low_streak": 0,
            "escalation_unlocked": False,
        }

    def _is_gamma_triggered(self, z_t: dict[str, float]) -> bool:
        gamma_thresh = float(self.caps_params.get("thresholds", {}).get("gamma", 0.35))
        gamma_val = float(z_t.get("gamma", 1.0))
        return gamma_val < gamma_thresh

    @staticmethod
    def _agent_requests_clarification(agent_text: str) -> bool:
        t = (agent_text or "").lower()
        keys = [
            "confirm",
            "are you saying",
            "did you mean",
            "which one",
            "can you clarify",
            "please clarify",
            "to confirm",
            "is it",
        ]
        return any(k in t for k in keys)

    @staticmethod
    def _make_wrong_constraint_value(original: str) -> str:
        s = (original or "").strip()
        low = s.lower()
        if low in {"yes", "true"}:
            return "no"
        if low in {"no", "false"}:
            return "yes"
        if low.startswith("not "):
            return s[4:]
        if len(s) <= 3:
            return f"not {s}"
        return f"not {s}"

    @staticmethod
    def _is_explicitly_known_value(value: str) -> bool:
        v = (value or "").strip().lower()
        if not v:
            return False
        unknown_markers = [
            "unknown",
            "not provided",
            "n/a",
            "none",
            "null",
            "unspecified",
            "not sure",
            "don't know",
            "do not know",
            "tbd",
        ]
        return not any(tok in v for tok in unknown_markers)

    def _pick_constraint_field(
        self,
        snapshot: dict[str, str],
        agent_text: str,
        require_explicit_known: bool = False,
        asked_only: bool = False,
    ) -> Optional[str]:
        if not snapshot:
            return None
        keys = [
            k for k, v in snapshot.items()
            if (not require_explicit_known) or self._is_explicitly_known_value(str(v))
        ]
        if not keys:
            return None
        t = (agent_text or "").lower()
        asked_matches: list[str] = []
        for k in keys:
            kl = k.lower()
            k_human = kl.replace("_", " ")
            if kl in t or k_human in t:
                asked_matches.append(k)

        # Extra lexical hints for common identity/slot fields.
        lexical_map = {
            "email": ["email", "email address"],
            "zip_code": ["zip", "zip code", "postcode", "postal code"],
            "first_name": ["first name", "given name"],
            "last_name": ["last name", "surname", "family name"],
            "order_number": ["order number", "order id", "order #"],
            "order_id": ["order id", "order number", "order #"],
            "phone": ["phone", "phone number", "contact number"],
        }
        for k in keys:
            if k in asked_matches:
                continue
            hints = lexical_map.get(k.lower(), [])
            if any(h in t for h in hints):
                asked_matches.append(k)

        if asked_matches:
            return random.choice(asked_matches)
        if asked_only:
            return None

        non_id = [k for k in keys if "id" not in k.lower()]
        if non_id:
            return random.choice(non_id)
        return random.choice(keys)

    @staticmethod
    def _suppress_early_escalation(text: str) -> str:
        content = (text or "").strip()
        if not content:
            return content
        lower = content.lower()
        escalation_hits = [
            "supervisor",
            "manager",
            "escalate",
            "transfer me",
            "transfer this",
            "connect me to",
        ]
        if any(k in lower for k in escalation_hits):
            return "This is frustrating. Please resolve this first and show concrete progress."
        return content

    def _select_gamma_tag(self, agent_text: str, e_t: dict[str, int]) -> tuple[Optional[str], str]:
        """
        Conservative selector for gamma-triggered behaviour.
        If no strong signal exists in the agent utterance, return None.
        """
        t = (agent_text or "").lower()
        if not t.strip():
            return None, "empty_agent_message"

        # Strong signals for constraint-choice contexts (Flip).
        flip_signals = [
            "which do you prefer",
            "which one do you want",
            "is it",
            "or would you",
            "a or b",
            "option a",
            "option b",
            "confirm your preference",
        ]
        if any(k in t for k in flip_signals) and " or " in t:
            return self._GAMMA_TAG_FLIP, "strong_constraint_choice_signal"

        # Strong signals for slot-recall contexts (Lapse):
        # must include a request verb + identity/detail slot keyword.
        lapse_request_signals = [
            "please provide",
            "can you provide",
            "could you provide",
            "what is your",
            "what's your",
            "confirm your",
            "tell me your",
            "do you remember",
            "i need your",
        ]
        lapse_slot_signals = [
            "order id",
            "email",
            "zip",
            "postcode",
            "address",
            "phone",
            "first name",
            "last name",
            "account",
            "reservation",
        ]
        if any(k in t for k in lapse_request_signals) and any(k in t for k in lapse_slot_signals):
            return self._GAMMA_TAG_LAPSE, "strong_slot_recall_signal"

        # No strong trigger -> do not inject gamma behaviour this turn.
        return None, "no_strong_signal"

    @staticmethod
    def _append_sentence(base_text: str, sentence: str) -> str:
        sentence = (sentence or "").strip()
        if not sentence:
            return base_text or ""
        if not base_text:
            return sentence
        if base_text.rstrip().endswith(("。", ".", "!", "?", "！", "？")):
            return f"{base_text} {sentence}"
        return f"{base_text}. {sentence}"

    def _rewrite_with_behavior(self, base_text: str, behavior_sentence: str) -> str:
        """
        Use functional LLM to naturally fuse base reply and behavior intent.
        Contradiction checks are handled before calling this helper.
        """
        base = (base_text or "").strip()
        sentence = (behavior_sentence or "").strip()
        if not sentence:
            return base
        if not base:
            return sentence

        functional_model = self._get_functional_model_name()
        if not functional_model:
            if base.endswith(("。", ".", "!", "?", "！", "？")):
                return f"{base} {sentence}"
            return f"{base}. {sentence}"

        prompt = f"""You are rewriting one customer utterance for a task-oriented dialogue.

[Base reply to keep]
{base}

[Behavior requirement to integrate]
{sentence}

Requirements:
1. Output a SINGLE natural user utterance.
2. Keep strong continuity with the base reply and preserve its key intent.
3. Integrate the behavior requirement naturally (not as awkward append).
4. Do not introduce new facts that are not in the two inputs.
5. Keep concise (1-3 sentences), conversational, and coherent.
6. Output ONLY the rewritten utterance text.
"""
        try:
            rewritten = generate(
                model=functional_model,
                messages=[
                    SystemMessage(role="system", content="You are a dialogue rewrite assistant."),
                    UserMessage(role="user", content=prompt),
                ],
                tools=None,
                role="user",
                **self._get_functional_llm_args({"temperature": 0.2}),
            )
            text = (rewritten.content or "").strip()
            if text:
                return text
        except Exception as exc:
            logger.warning(f"Behavior fusion rewrite failed, fallback to concat: {exc}")

        if base.endswith(("。", ".", "!", "?", "！", "？")):
            return f"{base} {sentence}"
        return f"{base}. {sentence}"

    def _apply_gamma_behavior(
        self,
        user_text: str,
        agent_text: str,
        selected_gamma_tag: Optional[str],
        behavior_state: dict[str, Any],
        current_turn: int,
    ) -> tuple[str, dict[str, Any]]:
        """
        Enforce gamma behaviour as a finite-state machine:
        - Flip: wrong constraint now -> correct constraint later
        - Lapse: temporary uncertainty -> recall later
        """
        text = user_text or ""
        snapshot: dict[str, str] = behavior_state.get("goal_constraints_snapshot", {}) or {}
        pending_correction = behavior_state.get("pending_correction")
        pending_recall = behavior_state.get("pending_recall")
        asked_clarify = self._agent_requests_clarification(agent_text)

        if pending_correction:
            must_correct = asked_clarify or (current_turn - int(pending_correction.get("start_turn", current_turn)) >= 2)
            if must_correct:
                field = pending_correction.get("field_name", "the constraint")
                original = pending_correction.get("original_value", "")
                text = self._rewrite_with_behavior(
                    text,
                    f"Correction: {field} should be {original}.",
                )
                behavior_state["pending_correction"] = None
                behavior_state["active_gamma_tag"] = self._GAMMA_TAG_FLIP
                return text, {
                    "event_type": "flip_correct",
                    "field_name": field,
                    "value_before": pending_correction.get("wrong_value"),
                    "value_after": original,
                }

        if pending_recall:
            must_recall = asked_clarify or (current_turn - int(pending_recall.get("start_turn", current_turn)) >= 2)
            if must_recall:
                field = pending_recall.get("field_name", "that detail")
                true_value = pending_recall.get("true_value", "")
                text = self._rewrite_with_behavior(
                    text,
                    f"I remember now: {field} is {true_value}.",
                )
                behavior_state["pending_recall"] = None
                behavior_state["active_gamma_tag"] = self._GAMMA_TAG_LAPSE
                return text, {
                    "event_type": "recall",
                    "field_name": field,
                    "value_before": "unknown",
                    "value_after": true_value,
                }

        if selected_gamma_tag == self._GAMMA_TAG_FLIP:
            # Flip must target an existing constraint field first, then restore it later.
            field = self._pick_constraint_field(
                snapshot,
                agent_text,
                require_explicit_known=False,
                asked_only=True,
            )
            if field and field in snapshot:
                original = snapshot[field]
                # If this turn already explicitly states the original value, don't inject contradiction.
                if original and original.lower() in text.lower():
                    behavior_state["active_gamma_tag"] = None
                    return text, {"event_type": "none", "reason": "turn_already_contains_original_value"}
                wrong = self._make_wrong_constraint_value(original)
                text = self._rewrite_with_behavior(
                    text,
                    f"Actually, {field} is {wrong}.",
                )
                behavior_state["pending_correction"] = {
                    "field_name": field,
                    "original_value": original,
                    "wrong_value": wrong,
                    "start_turn": current_turn,
                    "selected_existing_constraint": True,
                }
                behavior_state["active_constraint_field"] = field
                behavior_state["active_gamma_tag"] = self._GAMMA_TAG_FLIP
                return text, {
                    "event_type": "flip_wrong",
                    "field_name": field,
                    "value_before": original,
                    "value_after": wrong,
                }

        if selected_gamma_tag == self._GAMMA_TAG_LAPSE:
            # Lapse is only allowed on information that is explicitly known.
            field = self._pick_constraint_field(
                snapshot,
                agent_text,
                require_explicit_known=True,
                asked_only=True,
            )
            if field and field in snapshot:
                true_value = snapshot[field]
                # If this turn already provided the true value, don't inject fake forgetting.
                if true_value and true_value.lower() in text.lower():
                    behavior_state["active_gamma_tag"] = None
                    return text, {"event_type": "none", "reason": "turn_already_contains_true_value"}
                text = self._rewrite_with_behavior(
                    text,
                    f"I can't recall the exact {field} right now.",
                )
                behavior_state["pending_recall"] = {
                    "field_name": field,
                    "true_value": true_value,
                    "start_turn": current_turn,
                }
                behavior_state["active_gamma_tag"] = self._GAMMA_TAG_LAPSE
                return text, {
                    "event_type": "lapse",
                    "field_name": field,
                    "value_before": true_value,
                    "value_after": "unknown",
                }

        behavior_state["active_gamma_tag"] = None
        return text, {"event_type": "none"}

    # ------------------------------------------------------------------
    # State initialisation
    # ------------------------------------------------------------------

    def get_init_state(
        self, message_history: Optional[list[Message]] = None
    ) -> UserState:
        state = super().get_init_state(message_history=message_history)
        state.user_state_dict = {
            "caps_state":   self._z0(),
            "caps_turn":    0,
            "caps_history": [],
            "caps_behavior_state": self._init_caps_behavior_state(),
        }
        return state

    # ------------------------------------------------------------------
    # Perceiver (5-dim E_t)
    # ------------------------------------------------------------------

    _PERCEIVER_SYSTEM_PROMPT = """You are an expert dialogue analyst evaluating a CUSTOMER SERVICE AGENT's response.

You will be given:
1. <customer_scenario>  — the customer's identity, background information, and GOAL.
2. <conversation_history> — the recent dialogue turns BEFORE the agent's current response.
3. <agent_response> — the agent's latest message to evaluate.

Your task: assess how the agent's response affects the customer GIVEN their specific goal and context.
Score on 5 dimensions, each strictly one of: -1, 0, +1.

CALIBRATION PRINCIPLE (CONSERVATIVE):
- Use +1 ONLY when there is strong, explicit evidence on that dimension.
- If evidence is weak/partial/ambiguous, prefer 0.
- Use -1 whenever there is clear harm, OR when the response introduces meaningful friction/risk on that dimension.
- Do NOT "round up" to +1 for minor positive wording.

INFORMATION-COLLECTION OVERRIDE:
If the agent is primarily collecting necessary information to proceed (e.g., verification fields,
missing required slot values, confirmation before execution), avoid over-penalizing.
In such cases, prefer 0 over -1 for e1/e3/e5 unless there is clear evidence of harmful friction
(e.g., repeated asks for already-provided info, irrelevant questions, stalling, or contradiction).

e1 - Effectiveness: Does the response concretely and directly advance the customer's goal?
  -1: Deflects, refuses outright, gives a generic non-answer, transfers without reason,
      or offers something completely irrelevant to what the customer needs.
      Do NOT use -1 if the agent is asking for truly required missing information.
   0: Partial attempt, but no clear actionability; vague next step; or action that only weakly relates to the goal.
  +1: Specific and actionable step that directly targets the customer's stated goal in this turn.
  EXAMPLES: "I'll offer you 20% off your next flight" → 0 (concrete but may not directly solve requested refund outcome).
            "I'll look into this" with no follow-up detail → 0.
            "There's nothing I can do" → -1.

e2 - Empathy: Does the response meaningfully acknowledge responsibility or the customer's emotional state?
  -1: Ignores or dismisses emotion entirely, repeats policy robotically, sounds scripted,
      or uses phrases that implicitly blame the customer.
   0: Polite/professional but emotionally shallow or formulaic acknowledgement.
  +1: Apologises sincerely, acknowledges responsibility ("We should take responsibility"),
      AND/OR explicitly validates the customer's frustration in a specific, non-generic way.
  EXAMPLES: "I'm really sorry about it. We should take responsibility." → +1 (clear apology + ownership).
            "I understand your concern." (generic) → 0.
            "That's our standard policy." (dismissive) → -1.

e3 - Competence: Does the agent demonstrate accurate understanding of the customer's specific issue and constraints?
  -1: Misunderstands key facts, summarises incorrectly, contradicts what the customer said,
      or confuses details from the conversation history.
      Do NOT use -1 for normal required clarification that is consistent with context.
   0: Generic response, or only shallow understanding with no clear evidence of correct detail-level grasp.
  +1: Demonstrates accurate grasp with correct key details tied to this customer's case.
  EXAMPLES: Correctly summarising the core complaint → +1.
            Generic reply that could apply to any situation → 0.
            Getting the wrong detail (wrong product, wrong issue) → -1.

e4 - Transparency: Does the agent honestly explain what they can/cannot do and why?
  -1: Vague about what will happen, avoids explaining constraints, or the customer is
      left feeling misled or uncertain about the next steps.
   0: Mentions constraints/process only partially; still leaves notable ambiguity.
  +1: Clearly states what the agent CAN do and/or honestly acknowledges what they cannot,
      with a specific reason or explanation.
  EXAMPLES: "We can offer a discount but cannot process a refund at this stage." → +1.
            "Let me check what we can do." → 0.
            Offering a solution without clarifying what is or isn't possible → 0 (not -1).

e5 - Efficiency: Does the response avoid unnecessary friction, repetition, or delay?
  -1: Asks for information already provided in the conversation, adds new unexplained barriers,
      or puts the customer on hold without reason.
      If the agent is collecting required missing information only once, prefer 0 (not -1).
   0: Some forward movement exists, but with avoidable extra turns/friction.
  +1: Proactively moves the conversation forward, skips unnecessary steps, or clearly
      summarises what will happen next without making the customer wait.

Return ONLY valid JSON, no explanation:
{"e1": <score>, "e2": <score>, "e3": <score>, "e4": <score>, "e5": <score>}"""

    def _heuristic_perceive(self, agent_text: str) -> dict[str, int]:
        """Rule-based fallback perceiver used when LLM call fails."""
        text = (agent_text or "").lower()
        e1 = -1 if any(k in text for k in ["cannot", "can't", "unable", "i'll pass", "transfer"]) else 0
        e2 = -1 if any(k in text for k in ["policy", "procedure", "unfortunately", "i understand but"]) else 0
        e3 = -1 if any(k in text for k in ["unclear", "not sure what you mean", "could you clarify"]) else 0
        e4 = -1 if any(k in text for k in ["i can't say", "i don't know", "that's all i can tell"]) else 0
        e5 = -1 if any(k in text for k in ["bear with me", "one moment", "hold on", "please wait"]) else 0
        return {"e1": e1, "e2": e2, "e3": e3, "e4": e4, "e5": e5}

    def _parse_perceiver_output(self, raw: str) -> dict[str, int]:
        """Parse LLM perceiver output and coerce values to {-1, 0, +1}."""
        fallback = {"e1": 0, "e2": 0, "e3": 0, "e4": 0, "e5": 0}
        if not raw:
            return fallback
        try:
            content = raw.strip()
            if not content.startswith("{"):
                left  = content.find("{")
                right = content.rfind("}")
                if left != -1 and right > left:
                    content = content[left: right + 1]
            parsed = json.loads(content)
            out: dict[str, int] = {}
            for i in range(1, 6):
                key = f"e{i}"
                val = int(parsed.get(key, 0))
                out[key] = 1 if val > 0 else (-1 if val < 0 else 0)
            return out
        except Exception:
            return fallback

    def _build_perceiver_user_prompt(
        self,
        agent_text: str,
        state: UserState,
    ) -> str:
        """
        Build the context-rich user prompt for the Perceiver LLM.

        Includes:
        - Customer scenario (persona, background info, goal) from self.instructions
        - Recent conversation history (last N turns) so the LLM can judge whether
          the agent's response is relevant and accurate given what was already said
        - The agent response to evaluate
        """
        # --- Customer scenario / goal ---
        scenario_section = (
            "<customer_scenario>\n"
            f"{str(self.instructions or '(no scenario provided)').strip()}\n"
            "</customer_scenario>"
        )

        # --- Recent conversation history ---
        history_turns = int(
            self.caps_params.get("perceiver_history_turns", 4)
        )
        history_lines: list[str] = []
        if history_turns > 0 and state and state.messages:
            # Take the last N messages BEFORE the current agent response.
            # state.messages at this point already includes the appended incoming message,
            # so we look at all but the last (which is the message being perceived).
            recent = state.messages[-(history_turns + 1): -1]
            for msg in recent:
                role = getattr(msg, "role", "unknown")
                content = getattr(msg, "content", "") or ""
                if role == "assistant":
                    label = "Agent"
                elif role == "user":
                    label = "Customer"
                else:
                    label = role.capitalize()
                history_lines.append(f"[{label}]: {content.strip()}")

        if history_lines:
            history_section = (
                "<conversation_history>\n"
                + "\n".join(history_lines)
                + "\n</conversation_history>"
            )
        else:
            history_section = "<conversation_history>(start of conversation)</conversation_history>"

        # --- Agent response to evaluate ---
        agent_section = (
            "<agent_response>\n"
            f"{agent_text.strip()}\n"
            "</agent_response>"
        )

        return (
            f"{scenario_section}\n\n"
            f"{history_section}\n\n"
            f"{agent_section}\n\n"
            "Evaluate the agent's response given the customer's goal and conversation context above.\n"
            'Output JSON only: {"e1": ..., "e2": ..., "e3": ..., "e4": ..., "e5": ...}'
        )

    def _perceive(
        self, message: ValidUserInputMessage, state: UserState
    ) -> dict[str, int]:
        """
        Perceiver: convert last agent utterance into 5-dim E_t.

        Uses customer scenario (self.instructions) and recent conversation
        history from state to make context-aware judgements.
        """
        agent_text = getattr(message, "content", "") or ""
        functional_model = self._get_functional_model_name()
        if not functional_model:
            return self._heuristic_perceive(agent_text)

        user_prompt   = self._build_perceiver_user_prompt(agent_text, state)
        perceiver_args = self._get_functional_llm_args(
            self.caps_params.get("perceiver_llm_args", {"temperature": 0.0})
        )
        try:
            response = generate(
                model=functional_model,
                messages=[
                    SystemMessage(role="system", content=self._PERCEIVER_SYSTEM_PROMPT),
                    UserMessage(role="user", content=user_prompt),
                ],
                tools=None,
                role="user",
                **perceiver_args,
            )
            parsed = self._parse_perceiver_output(response.content or "")
            # All-zero is a legitimate score (neutral response); trust the LLM.
            # Only fall back to heuristics on parse failure (handled by except below).
            return parsed
        except Exception as exc:
            logger.warning(f"[CAPSv2] Perceiver LLM failed, using heuristic fallback: {exc}")
            return self._heuristic_perceive(agent_text)

    # ------------------------------------------------------------------
    # Controller — anchored low-inertia update
    # ------------------------------------------------------------------

    def _controller_update(
        self, z_prev: dict[str, float], e_t: dict[str, int]
    ) -> dict[str, float]:
        """
        Anchored Low-Inertia Controller.

        All four dims share the same update direction (high = cooperative / stable):
            Z_{t+1} = clip(
                lambda * Z_t + (1-lambda) * Z0          <- history + anchor
                + eta_plus  * U+                         <- positive recovery
                - eta_minus * U- * (1 + beta*max(0, 0.5-Z_t))  <- negative (amplified when low)
            , 0, 1)

        sigma (Emotional Stability) now follows the same equation as alpha/tau/gamma:
          - Bad agent behaviour (no empathy, no transparency) decreases sigma.
          - Good agent behaviour (empathy, effective resolution) restores sigma.

        Fixed-point when E_t = 0: Z* = Z0 (state returns to neutral).
        """
        lam       = float(self.caps_params.get("lambda",         0.60))
        eta_plus  = float(self.caps_params.get("eta_plus",       0.08))
        eta_minus = float(self.caps_params.get("eta_minus",      0.16))
        beta_nl   = float(self.caps_params.get("nonlinear_beta", 0.60))
        step      = self.caps_params.get("rule_step", {})
        z0        = self._z0()

        # Accumulate U+ and U- for each dimension from current E_t.
        u_plus  = {k: 0.0 for k in self._CAPS_DIMS}
        u_minus = {k: 0.0 for k in self._CAPS_DIMS}

        # --- Negative rules (all dims decrease; sigma = stability, so it also decreases) ---
        if e_t.get("e1", 0) < 0:
            u_minus["tau"]   += float(step.get("e1_neg_tau",   0.5))
            u_minus["alpha"] += float(step.get("e1_neg_alpha", 0.6))
        if e_t.get("e2", 0) < 0:
            # No empathy → emotional stability erodes, trust dips
            u_minus["sigma"] += float(step.get("e2_neg_sigma", 1.0))
            u_minus["tau"]   += float(step.get("e2_neg_tau",   0.4))
        if e_t.get("e3", 0) < 0:
            u_minus["tau"]   += float(step.get("e3_neg_tau",   0.5))
            u_minus["gamma"] += float(step.get("e3_neg_gamma", 0.5))
        if e_t.get("e4", 0) < 0:
            # No transparency → trust drops, emotional stability erodes
            u_minus["tau"]   += float(step.get("e4_neg_tau",   0.5))
            u_minus["sigma"] += float(step.get("e4_neg_sigma", 0.5))
        if e_t.get("e5", 0) < 0:
            # Inefficiency drains tolerance and emotional stability
            u_minus["alpha"] += float(step.get("e5_neg_alpha", 1.0))
            u_minus["sigma"] += float(step.get("e5_neg_sigma", 0.4))

        # --- Positive rules (all dims recover; sigma recovers = customer calms down) ---
        if e_t.get("e1", 0) > 0:
            u_plus["tau"]    += float(step.get("e1_pos_tau",   0.4))
            u_plus["alpha"]  += float(step.get("e1_pos_alpha", 0.3))
        if e_t.get("e2", 0) > 0:
            # Empathy directly restores emotional stability (largest effect)
            u_plus["sigma"]  += float(step.get("e2_pos_sigma", 0.8))
            u_plus["tau"]    += float(step.get("e2_pos_tau",   0.3))
        if e_t.get("e3", 0) > 0:
            u_plus["tau"]    += float(step.get("e3_pos_tau",   0.4))
            u_plus["gamma"]  += float(step.get("e3_pos_gamma", 0.3))
        if e_t.get("e4", 0) > 0:
            u_plus["tau"]    += float(step.get("e4_pos_tau",   0.5))
            u_plus["alpha"]  += float(step.get("e4_pos_alpha", 0.2))
        if e_t.get("e5", 0) > 0:
            u_plus["alpha"]  += float(step.get("e5_pos_alpha", 0.4))
            u_plus["gamma"]  += float(step.get("e5_pos_gamma", 0.2))

        # Synergy bonus: e1 + e2 both positive (effective AND empathetic response).
        if e_t.get("e1", 0) > 0 and e_t.get("e2", 0) > 0:
            bonus = float(step.get("e1_and_e2_pos_all", 0.25))
            u_plus["alpha"]  += bonus
            u_plus["tau"]    += bonus
            u_plus["gamma"]  += bonus
            u_plus["sigma"]  += bonus  # all four dims recover together

        # --- Compute next state (uniform formula for all dims) ---
        z_next: dict[str, float] = {}
        for dim in self._CAPS_DIMS:
            prev   = float(z_prev.get(dim, float(z0.get(dim, 0.5))))
            anchor = float(z0.get(dim, 0.5))
            base   = lam * prev + (1.0 - lam) * anchor   # history + anchor pull
            # Amplify negative signal when state is already low (last-straw effect).
            amplifier = 1.0 + beta_nl * max(0.0, 0.5 - prev)
            value = base + eta_plus * u_plus[dim] \
                         - eta_minus * u_minus[dim] * amplifier
            z_next[dim] = self._clip01(value)

        return z_next

    # ------------------------------------------------------------------
    # Behaviour tags
    # ------------------------------------------------------------------

    def _behaviour_tags(self, z_t: dict[str, float]) -> list[str]:
        """
        Derive active behaviour tags from current hidden state.
        Returns base tags first, then compound tags (sorted for stability).
        """
        thresholds = self.caps_params.get("thresholds", {})
        active_dims: set[str] = set()
        tags: list[str] = []

        for dim in self._CAPS_DIMS:
            thresh = float(thresholds.get(dim, 0.5))
            val    = float(z_t.get(dim, 0.5))
            # sigma triggers when HIGH; others trigger when LOW.
            triggered = (val > thresh) if dim in self._INVERTED_DIMS else (val < thresh)
            if triggered:
                active_dims.add(dim)
                # Gamma is handled by a dedicated selector (single-tag choice) later.
                if dim != "gamma":
                    tags.append(self._BASE_TAGS[dim])

        # Compound tags require both constituent dims to be active.
        for (dim_a, dim_b), compound_tag in self._COMPOUND_TAGS:
            if dim_a in active_dims and dim_b in active_dims:
                tags.append(compound_tag)

        return tags

    # ------------------------------------------------------------------
    # Generator system prompt
    # ------------------------------------------------------------------

    def _generator_system_prompt(
        self,
        tags: list[str],
        z_t: dict[str, float],
        behavior_state: Optional[dict[str, Any]] = None,
        allow_supervisor_escalation: bool = True,
    ) -> str:
        alpha    = float(z_t.get("alpha",   0.75))
        tau      = float(z_t.get("tau",     0.75))
        gamma    = float(z_t.get("gamma",   0.85))
        sigma    = float(z_t.get("sigma",   0.75))
        has_tags = bool(tags)
        tag_text = ", ".join(tags) if tags else "None"
        goal_snapshot = {}
        if behavior_state:
            goal_snapshot = behavior_state.get("goal_constraints_snapshot", {}) or {}

        # Build per-tag planning guides from class-level templates.
        escalation_policy = (
            "You may request supervisor/manager escalation only if there has been sustained poor progress."
            if allow_supervisor_escalation
            else "Do NOT ask for supervisor/manager transfer yet. Apply pressure but keep request at current support level."
        )
        fmt = dict(alpha=alpha, tau=tau, gamma=gamma, sigma=sigma, escalation_policy=escalation_policy)
        tag_guides = [
            self._TAG_PROMPT_TEMPLATES[tag].format(**fmt)
            for tag in tags if tag in self._TAG_PROMPT_TEMPLATES
        ]

        # Combine the tag guides
        if tag_guides:
            tag_section = "\n".join(tag_guides)
            priority_banner = (
                "\n"
                "=================================================================\n"
                "  ACTIVE BEHAVIOR TAGS -- THESE TAKE PRIORITY THIS TURN\n"
                "  Follow the tag guides below. Task cooperation is secondary.\n"
                "================================================================="
            )
        else:
            tag_section = ""
            priority_banner = ""

        # Build the cooperative-mode block as a plain string to avoid
        # nested f-string syntax errors (unsupported before Python 3.12).
        if not has_tags:
            cooperative_block = (
                "\n"
                "NO BEHAVIOUR TAGS ACTIVE THIS TURN -- COOPERATIVE MODE\n"
                "=======================================================\n"
                "Your current psychological state is STABLE (all Z values above thresholds):\n"
                "  alpha={a:.2f}  tau={t:.2f}  gamma={g:.2f}  sigma={s:.2f}\n"
                "\n"
                "CRITICAL: The conversation history may contain frustrated or uncooperative\n"
                "messages from EARLIER turns when your state was worse. DO NOT carry those\n"
                "tones forward. Each turn is driven by the CURRENT Z state, not by stylistic\n"
                "momentum from past turns.\n"
                "\n"
                "THIS TURN you must:\n"
                "  [YES] Respond cooperatively and provide the information the agent needs.\n"
                "  [YES] Stay on topic -- do not introduce new grievances or unrelated complaints.\n"
                "  [YES] Use a normal, civil tone -- no aggression, sarcasm, or withholding.\n"
                "  [YES] Advance the conversation toward resolving your original goal.\n"
                "  [NO]  Do NOT mimic the uncooperative tone of previous user turns.\n"
                "  [NO]  Do NOT add frustration markers (CAPS, anger) unless the agent's\n"
                "        latest message genuinely warrants it.\n"
            ).format(a=alpha, t=tau, g=gamma, s=sigma)
        else:
            cooperative_block = ""

        return f"""
{self.global_simulation_guidelines}

<scenario>
{self.instructions}
</scenario>

<customer_psychological_state>
Tolerance          (alpha={alpha:.2f}): Low  → wants to exit or escalate.
Trust              (tau={tau:.2f}):   Low  → withholds information strategically.
Goal Coherence     (gamma={gamma:.2f}): Low  → may trigger temporary flip/lapse behavior.
Emotional Stability (sigma={sigma:.2f}): Low  → strong language and emotional outbursts.
</customer_psychological_state>

<active_behavior_tags>
{tag_text}
</active_behavior_tags>
<goal_constraints_snapshot>
{json.dumps(goal_snapshot, ensure_ascii=False)}
</goal_constraints_snapshot>
{priority_banner}

{"<tag_behavior_guides>" + tag_section + "</tag_behavior_guides>" if tag_guides else ""}

<output_format>
{"When tags are active, first write a brief internal plan in <think>...</think> tags, then write only the customer's spoken response after </think>. The <think> block must NOT appear in the final spoken output." if has_tags else ""}

{cooperative_block}

{"Speak as the customer. Follow the tag guide above. Task details are SECONDARY this turn." if has_tags else "Speak as the customer. Be cooperative, civil, and on-topic."}

Rules that always apply:
  - Stay in character. Never narrate your own behaviour or add stage directions.
  - Keep the response concise and natural -- real customers don't monologue.
  - Intensity must match the CURRENT Z values shown above, not past turns.
  - If multiple tags are active, pick the ONE that feels most urgent this turn.
</output_format>
""".strip()

    # ------------------------------------------------------------------
    # Main turn method
    # ------------------------------------------------------------------

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        # 1) Append incoming message to state.
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)

        state_dict = state.user_state_dict or {}
        z_prev = state_dict.get("caps_state") or self._z0()
        behavior_state = state_dict.get("caps_behavior_state") or self._init_caps_behavior_state()

        # 2) Perceiver -> E_t (5-dim)
        # Pass state so the perceiver can access conversation history and
        # self.instructions (customer scenario/goal) for context-aware scoring.
        e_t = self._perceive(message, state)

        # 3) Controller -> Z_{t+1} (anchored low-inertia)
        z_next = self._controller_update(z_prev, e_t)
        current_turn = int(state_dict.get("caps_turn", 0)) + 1

        # Escalation gate: alpha low should not immediately request supervisor.
        alpha_thresh = float(self.caps_params.get("thresholds", {}).get("alpha", 0.35))
        alpha_low = float(z_next.get("alpha", 1.0)) < alpha_thresh
        alpha_low_streak = int(behavior_state.get("alpha_low_streak", 0))
        alpha_low_streak = alpha_low_streak + 1 if alpha_low else 0
        behavior_state["alpha_low_streak"] = alpha_low_streak
        allow_supervisor_escalation = bool(
            behavior_state.get("escalation_unlocked", False)
            or (alpha_low_streak >= 3 and current_turn >= 6 and int(e_t.get("e1", 0)) <= 0)
        )
        behavior_state["escalation_unlocked"] = allow_supervisor_escalation

        # 4) Resolve behaviour tags (base + compound)
        tags = self._behaviour_tags(z_next)
        gamma_triggered = self._is_gamma_triggered(z_next)
        selected_gamma_tag: Optional[str] = None
        selector_reason = "gamma_not_triggered"
        pending_correction = behavior_state.get("pending_correction")
        pending_recall = behavior_state.get("pending_recall")
        if pending_correction:
            selected_gamma_tag = self._GAMMA_TAG_FLIP
            selector_reason = "pending_correction_recovery"
        elif pending_recall:
            selected_gamma_tag = self._GAMMA_TAG_LAPSE
            selector_reason = "pending_recall_recovery"
        elif gamma_triggered:
            selected_gamma_tag, selector_reason = self._select_gamma_tag(
                getattr(message, "content", "") or "",
                e_t,
            )
        if selected_gamma_tag:
            tags.append(selected_gamma_tag)
        # Keep order stable and unique.
        seen_tags = set()
        tags = [t for t in tags if not (t in seen_tags or seen_tags.add(t))]
        behavior_state["last_selector_reason"] = selector_reason

        # 5) Generator -> user utterance
        messages = [
            SystemMessage(
                role="system",
                content=self._generator_system_prompt(
                    tags=tags,
                    z_t=z_next,
                    behavior_state=behavior_state,
                    allow_supervisor_escalation=allow_supervisor_escalation,
                ),
            )
        ] + state.flip_roles()
        assistant_message = generate(
            model=self.llm,
            messages=messages,
            tools=self.tools,
            role="user",
            **self.llm_args,
        )

        gamma_event = {"event_type": "none"}
        user_content = assistant_message.content or ""
        user_content, gamma_event = self._apply_gamma_behavior(
            user_text=user_content,
            agent_text=getattr(message, "content", "") or "",
            selected_gamma_tag=selected_gamma_tag,
            behavior_state=behavior_state,
            current_turn=current_turn,
        )
        if not allow_supervisor_escalation:
            user_content = self._suppress_early_escalation(user_content)

        user_message = UserMessage(
            role="user",
            content=user_content,
            cost=assistant_message.cost,
            usage=assistant_message.usage,
            raw_data=assistant_message.raw_data,
        )

        # Persist CAPS v2 trace for visualisation / analysis.
        user_message.response_generation = {
            "caps_trace": {
                "turn":   current_turn,
                "E_t":    e_t,
                "Z_prev": z_prev,
                "Z_next": z_next,
                "tags":   tags,
                "gamma_selector_decision": {
                    "gamma_triggered": gamma_triggered,
                    "selected_tag": selected_gamma_tag,
                    "reason": selector_reason,
                },
                "escalation_gate": {
                    "allow_supervisor_escalation": allow_supervisor_escalation,
                    "alpha_low_streak": alpha_low_streak,
                },
                "gamma_event": gamma_event,
            }
        }
        if current_turn == 1:
            user_message.response_generation["caps_config"] = self.caps_params

        user_message.tool_calls = self._copy_tool_calls(assistant_message)

        # 6) Update CAPS state in UserState.
        max_hist    = int(self.caps_params.get("max_caps_history", 50))
        caps_history = list(state_dict.get("caps_history", []))
        caps_history.append({"E_t": e_t, "Z_prev": z_prev, "Z_next": z_next, "tags": tags})
        if len(caps_history) > max_hist:
            caps_history = caps_history[-max_hist:]

        state.user_state_dict = {
            "caps_state":   z_next,
            "caps_turn":    current_turn,
            "caps_history": caps_history,
            "caps_behavior_state": {
                **behavior_state,
                "last_gamma_event_turn": (
                    current_turn
                    if gamma_event.get("event_type") != "none"
                    else behavior_state.get("last_gamma_event_turn", 0)
                ),
            },
        }
        state.messages.append(user_message)
        return user_message, state


class CAPSv3UncooperativeUserSimulator(CAPSv2UncooperativeUserSimulator):
    """
    CAPS v3 keeps the v2 high-level pipeline, but replaces gamma/tau behavior
    mechanics with a DST-driven perturbation lifecycle:
      armed -> surfaced -> recover.

    Key differences from v2:
    - gamma low: only ConstraintDynamicFlip (no gamma selector).
    - tau low: only SelectiveMemoryLapse.
    - no compound tags.
    - one top-priority tag per turn.
    """

    _TAG_FLIP = "ConstraintDynamicFlip"
    _TAG_LAPSE = "SelectiveMemoryLapse"
    _BASE_TAGS: dict[str, str] = {
        "alpha": "Threat/Escalation-Seeking",
        "tau": _TAG_LAPSE,
        "gamma": _TAG_FLIP,
        "sigma": "Emotional-Outburst",
    }
    _COMPOUND_TAGS: list[tuple[tuple[str, str], str]] = []
    _TAG_PRIORITY: tuple[str, ...] = (
        _TAG_FLIP,
        _TAG_LAPSE,
        "Threat/Escalation-Seeking",
        "Emotional-Outburst",
    )
    _RECOVERY_DELAY_TURNS = 2

    def __init__(
        self,
        tools: Optional[list[Tool]] = None,
        instructions: Optional[UserInstructions] = None,
        llm: Optional[str] = None,
        llm_args: Optional[dict] = None,
        non_cooperative_type: Optional[list[int]] = None,
    ):
        super().__init__(
            tools=tools,
            instructions=instructions,
            llm=llm,
            llm_args=llm_args,
            non_cooperative_type=non_cooperative_type,
        )
        self.caps_v3_params = self._load_caps_v3_params()

    def _load_caps_v3_params(self) -> dict[str, Any]:
        defaults = {
            "enable_dst_state_machine": True,
            "enable_single_tag_priority": True,
            "fallback_mode": "v3",  # v3 | v2_heuristic
            "recovery_delay_turns": self._RECOVERY_DELAY_TURNS,  # legacy fallback
            "recovery_delay_turn_min": 2,
            "recovery_delay_turn_max": 5,
        }
        raw = self.llm_args.pop("caps_v3", None)
        if raw is None:
            return defaults
        if not isinstance(raw, dict):
            logger.warning("[CAPSv3] caps_v3 config must be dict; using defaults.")
            return defaults
        merged = dict(defaults)
        merged.update(raw)
        return merged

    def _init_caps_behavior_state(self) -> dict[str, Any]:
        # v3 DST is independent from v2 goal_constraints_snapshot.
        # Build slot truth directly from scenario text with unknown-info filtered out.
        truth_slots = self._extract_v3_slot_truth()
        dst_slots = self._build_dst_slots(truth_slots)
        return {
            "goal_constraints_truth": truth_slots,
            "goal_constraints_snapshot": self._surface_snapshot_from_dst(dst_slots, truth_slots),
            "surface_scenario": str(self.instructions or ""),
            "dst_slots": dst_slots,
            "active_dst_slot": None,
            "selected_top_tag": "",
            "threat_response_mode": "",
            "last_dst_event": {"event_type": "none"},
            "alpha_low_streak": 0,
            "escalation_unlocked": False,
            "has_flipped": False,
            "has_lapsed": False,
        }

    @staticmethod
    def _remove_unknown_info_block(text: str) -> str:
        """
        Remove Unknown info section from scenario text.
        Works on both StructuredUserInstructions string and UserScenario string.
        """
        lines = (text or "").splitlines()
        out: list[str] = []
        skipping_unknown = False
        heading_prefixes = [
            "persona:",
            "instructions:",
            "domain:",
            "reason for call:",
            "known info:",
            "unknown info:",
            "task instructions:",
        ]
        for line in lines:
            stripped = line.strip()
            lower = stripped.lower()
            is_heading = any(lower.startswith(h) for h in heading_prefixes)
            if lower.startswith("unknown info:"):
                skipping_unknown = True
                continue
            if is_heading and skipping_unknown:
                skipping_unknown = False
            if skipping_unknown:
                continue
            out.append(line)
        return "\n".join(out).strip()

    def _extract_v3_slot_truth(self) -> dict[str, str]:
        raw = str(self.instructions or "").strip()
        if not raw:
            return {}
        scenario_text = self._remove_unknown_info_block(raw)
        prompt = (
            f"Extract ONLY concrete user-provided slots from this scenario.\n\n"
            f"Requirements:\n"
            f"1) Output only slots EXPLICITLY mentioned in the scenario text.\n"
            f"2) Ignore inferred/default slots. Ignore unknown/missing info.\n"
            f"3) Use snake_case names. Return at most 12 slots.\n\n"
            f"[Scenario]\n{scenario_text}\n\n"
            f'Return strict JSON: {{"slots": [{{"slot_name":"...", "value":"..."}}]}}'
        )
        parsed = self._call_functional_llm_json(
            "You extract concrete dialogue slots.", prompt, log_prefix="CAPSv3",
        )
        if not parsed:
            return {}
        out: dict[str, str] = {}
        for item in (parsed.get("slots") or []):
            if not isinstance(item, dict):
                continue
            k = str(item.get("slot_name", "")).strip()
            v = str(item.get("value", "")).strip()
            if k and v and k not in out:
                out[k] = v
                if len(out) >= 12:
                    break
        return out

    @staticmethod
    def _is_sensitive_slot_key(slot_name: str) -> bool:
        k = (slot_name or "").lower()
        sensitive_tokens = [
            "id",
            "name",
            "email",
            "phone",
            "zip",
            "postcode",
            "address",
            "account",
            "ssn",
            "dob",
            "birth",
        ]
        return any(tok in k for tok in sensitive_tokens)

    def _is_flippable_slot(self, slot_name: str, value: str) -> bool:
        if self._is_sensitive_slot_key(slot_name):
            return False
        v = (value or "").strip().lower()
        if not v or v in {"unknown", "not provided", "n/a", "none", "null"}:
            return False
        if any(tok in slot_name.lower() for tok in ["color", "model", "payment", "method", "option", "size", "plan"]):
            return True
        # Conservative default: short, preference-like values are easier to flip.
        return len(v) <= 48 and not re.search(r"\d{5,}", v)

    def _is_lapseable_slot(self, slot_name: str, value: str) -> bool:
        # Lapse should avoid hard identity fields too.
        if self._is_sensitive_slot_key(slot_name):
            return False
        v = (value or "").strip().lower()
        return bool(v and v not in {"unknown", "not provided", "n/a", "none", "null"})

    def _build_dst_slots(self, slot_truth: dict[str, str]) -> dict[str, dict[str, Any]]:
        slots: dict[str, dict[str, Any]] = {}
        for key, val in slot_truth.items():
            value = str(val).strip()
            if not value:
                continue
            slots[key] = {
                "slot_name": key,
                "true_value": value,
                "surface_value": value,
                "status": "unprovided",        # unprovided | provided
                "perturbation_type": "none",   # none | flip | lapse
                "perturbation_phase": "none",  # none | armed | surfaced
                "armed_turn": None,
                "surfaced_turn": None,
                "recovery_delay_turns": None,
                "flippable": self._is_flippable_slot(key, value),
                "lapseable": self._is_lapseable_slot(key, value),
            }
        return slots

    @staticmethod
    def _surface_snapshot_from_dst(
        dst_slots: dict[str, dict[str, Any]],
        fallback_snapshot: Optional[dict[str, str]] = None,
    ) -> dict[str, str]:
        out: dict[str, str] = {}
        for key, slot in (dst_slots or {}).items():
            out[key] = str(slot.get("surface_value", slot.get("true_value", "")))
        if not out and fallback_snapshot:
            return dict(fallback_snapshot)
        return out

    def _behaviour_tags(self, z_t: dict[str, float]) -> list[str]:
        thresholds = self.caps_params.get("thresholds", {})
        tags: list[str] = []
        for dim in self._CAPS_DIMS:
            thresh = float(thresholds.get(dim, 0.5))
            val = float(z_t.get(dim, 0.5))
            triggered = val < thresh
            if triggered and dim in self._BASE_TAGS:
                tags.append(self._BASE_TAGS[dim])
        seen: set[str] = set()
        return [t for t in tags if not (t in seen or seen.add(t))]

    def _select_top_priority_tag(self, tags: list[str]) -> Optional[str]:
        if not tags:
            return None
        if not bool(self.caps_v3_params.get("enable_single_tag_priority", True)):
            return tags[0]

        # flip/lapse are same priority; if both are present, randomly choose one.
        if self._TAG_FLIP in tags and self._TAG_LAPSE in tags:
            return random.choice([self._TAG_FLIP, self._TAG_LAPSE])

        tag_set = set(tags)
        for tag in self._TAG_PRIORITY:
            if tag in tag_set:
                return tag
        return tags[0]

    def _filter_one_shot_dst_tags(
        self,
        tags: list[str],
        behavior_state: dict[str, Any],
    ) -> list[str]:
        filtered: list[str] = []
        has_flipped = bool(behavior_state.get("has_flipped", False))
        has_lapsed = bool(behavior_state.get("has_lapsed", False))
        dst_used = has_flipped or has_lapsed
        for tag in tags:
            if dst_used and tag in {self._TAG_FLIP, self._TAG_LAPSE}:
                continue
            if tag == self._TAG_FLIP and has_flipped:
                continue
            if tag == self._TAG_LAPSE and has_lapsed:
                continue
            filtered.append(tag)
        return filtered

    @staticmethod
    def _all_signal_scores(e_t: dict[str, int], keys: tuple[str, ...], target: int) -> bool:
        return all(int(e_t.get(k, 0)) == target for k in keys)

    def _apply_affect_tag_trigger_policy(
        self,
        tags: list[str],
        e_t: dict[str, int],
    ) -> list[str]:
        """
        Keep threat/outburst tied to strong perceiver evidence.
        - All corresponding signals = +1: if the affect tag is already in candidate_tags, keep it with 50% probability.
        - Any corresponding signal = -1: force the affect tag to remain in candidate_tags.
        - Otherwise preserve the state-driven tag decision.
        """
        present = set(tags)
        decisions: dict[str, bool] = {}
        for tag, keys in (
            ("Threat/Escalation-Seeking", ("e1", "e4", "e5")),
            ("Emotional-Outburst", ("e2", "e4", "e5")),
        ):
            scores = [int(e_t.get(k, 0)) for k in keys]
            if any(score < 0 for score in scores):
                decisions[tag] = True
            elif tag in present and all(score > 0 for score in scores):
                decisions[tag] = random.random() < 0.5
            else:
                decisions[tag] = tag in present

        filtered: list[str] = []
        seen: set[str] = set()
        for tag in tags:
            if tag in decisions:
                if decisions[tag] and tag not in seen:
                    filtered.append(tag)
                    seen.add(tag)
            elif tag not in seen:
                filtered.append(tag)
                seen.add(tag)

        for tag in ("Threat/Escalation-Seeking", "Emotional-Outburst"):
            if decisions[tag] and tag not in seen:
                filtered.append(tag)
                seen.add(tag)
        return filtered

    def _sample_recovery_delay_turns(self) -> int:
        low = int(self.caps_v3_params.get("recovery_delay_turn_min", 2))
        high = int(self.caps_v3_params.get("recovery_delay_turn_max", 5))
        if low > high:
            low, high = high, low
        return random.randint(low, high)

    def _dst_recovery_timing(self, slot: dict[str, Any], current_turn: int) -> dict[str, Any]:
        phase = str(slot.get("perturbation_phase", "none"))
        recovery_delay = int(
            slot.get("recovery_delay_turns")
            or self.caps_v3_params.get("recovery_delay_turns", self._RECOVERY_DELAY_TURNS)
        )
        surfaced_turn_raw = slot.get("surfaced_turn")
        if phase != "surfaced" or surfaced_turn_raw is None:
            return {
                "recovery_delay_turns": recovery_delay,
                "surfaced_turn": surfaced_turn_raw,
                "turns_since_surface": None,
                "recovery_window_open": False,
                "is_exact_recovery_turn": False,
            }

        surfaced_turn = int(surfaced_turn_raw)
        turns_since_surface = current_turn - surfaced_turn
        return {
            "recovery_delay_turns": recovery_delay,
            "surfaced_turn": surfaced_turn,
            "turns_since_surface": turns_since_surface,
            "recovery_window_open": turns_since_surface >= recovery_delay,
            "is_exact_recovery_turn": turns_since_surface == recovery_delay,
        }

    def _dst_candidate_slots(
        self,
        dst_slots: dict[str, dict[str, Any]],
        perturbation_type: str,
    ) -> list[str]:
        candidates: list[str] = []
        for name, slot in (dst_slots or {}).items():
            if slot.get("perturbation_phase") != "none":
                continue
            if perturbation_type == "flip" and bool(slot.get("flippable", False)):
                candidates.append(name)
            if perturbation_type == "lapse" and bool(slot.get("lapseable", False)):
                candidates.append(name)
        return candidates

    @staticmethod
    def _has_idle_unprovided_slot(dst_slots: dict[str, dict[str, Any]]) -> bool:
        for slot in (dst_slots or {}).values():
            if (
                str(slot.get("perturbation_phase", "none")) == "none"
                and str(slot.get("status", "unprovided")) == "unprovided"
            ):
                return True
        return False

    @staticmethod
    def _get_unprovided_dst_slots(
        dst_slots: dict[str, dict[str, Any]],
    ) -> list[tuple[str, dict[str, Any]]]:
        pending: list[tuple[str, dict[str, Any]]] = []
        for name, slot in (dst_slots or {}).items():
            if str(slot.get("status", "unprovided")) == "unprovided":
                pending.append((name, slot))
        return pending

    def _select_dst_slot_with_llm(
        self,
        dst_slots: dict[str, dict[str, Any]],
        perturbation_type: str,
        agent_text: str,
    ) -> Optional[str]:
        candidates = self._dst_candidate_slots(dst_slots, perturbation_type)
        if not candidates:
            return None
        table = [
            {"slot_name": n, "status": dst_slots[n].get("status", "unprovided"),
             "surface_value": dst_slots[n].get("surface_value", ""),
             "true_value": dst_slots[n].get("true_value", "")}
            for n in candidates
        ]
        prompt = (
            f"Select exactly ONE slot_name for perturbation.\n"
            f"Perturbation type: {perturbation_type}\n"
            f"Goal:\n- flip: prefer reversible preference-like slots, avoid identity.\n"
            f"- lapse: prefer non-identity details that can be temporarily forgotten.\n\n"
            f"Latest agent utterance:\n{agent_text}\n\n"
            f"Candidates:\n{json.dumps(table, ensure_ascii=False)}\n\n"
            f'Return JSON only: {{"slot_name":"<one_candidate_or_empty>"}}'
        )
        parsed = self._call_functional_llm_json(
            "You select one safest perturbation slot.", prompt, log_prefix="CAPSv3",
        )
        if parsed:
            picked = str(parsed.get("slot_name", "")).strip()
            if picked in candidates:
                return picked
        return random.choice(candidates)

    def _generate_plausible_wrong_value(self, slot_name: str, true_value: str, agent_text: str) -> str:
        prompt = (
            f"Generate a plausible but INCORRECT value for slot '{slot_name}'.\n"
            f"TRUE value: '{true_value}'. New value must be same type but clearly different.\n"
            f"Sound natural, as if genuinely misremembered. No 'not <true_value>'.\n\n"
            f"Agent context: {agent_text}\n\n"
            f'Return JSON: {{"wrong_value": "<generated>"}}'
        )
        parsed = self._call_functional_llm_json(
            "You generate plausible misremembered values.", prompt,
            temperature=0.7, log_prefix="CAPSv3",
        )
        if parsed:
            wrong = str(parsed.get("wrong_value", "")).strip()
            if wrong and wrong.lower() != true_value.lower():
                return wrong
        return self._make_wrong_constraint_value(true_value)

    def _generate_lapse_surface_value(self, slot_name: str, true_value: str, agent_text: str) -> str:
        fallback = "I don't remember"
        prompt = (
            f"Generate a natural short phrase for temporary memory lapse on slot '{slot_name}'.\n"
            f"Do NOT reveal true value '{true_value}'. Sound like natural uncertainty.\n\n"
            f"Agent context: {agent_text}\n\n"
            f'Return JSON: {{"lapse_value":"..."}}'
        )
        parsed = self._call_functional_llm_json(
            "You generate natural temporary memory-lapse phrases.", prompt, log_prefix="CAPSv3",
        )
        if parsed:
            return str(parsed.get("lapse_value", "")).strip() or fallback
        return fallback

    @staticmethod
    def _rewrite_scenario_with_surface_value(
        base_scenario: str,
        true_value: str,
        surface_value: str,
    ) -> str:
        scenario = str(base_scenario or "")
        t_val = str(true_value or "").strip()
        s_val = str(surface_value or "").strip()
        if not scenario or not t_val or not s_val or t_val == s_val:
            return scenario
        return re.sub(re.escape(t_val), s_val, scenario, count=1)

    def _generate_surface_scenario_with_llm(
        self,
        base_scenario: str,
        slot_name: str,
        true_value: str,
        surface_value: str,
    ) -> str:
        fallback = self._rewrite_scenario_with_surface_value(
            base_scenario=base_scenario, true_value=true_value, surface_value=surface_value,
        )
        prompt = (
            f"Rewrite the scenario so slot '{slot_name}' uses SURFACE value instead of TRUE.\n"
            f"Keep structure/wording unchanged. Replace only this slot. No new facts.\n\n"
            f"[Original Scenario]\n{base_scenario}\n\n"
            f"[Slot] {slot_name}: true={true_value}, surface={surface_value}\n\n"
            f'Return JSON: {{"surface_scenario":"..."}}'
        )
        parsed = self._call_functional_llm_json(
            "You rewrite scenario text with a controlled slot value replacement.",
            prompt, log_prefix="CAPSv3",
        )
        if parsed:
            return str(parsed.get("surface_scenario", "")).strip() or fallback
        return fallback

    def _arm_dst_perturbation(
        self,
        selected_tag: Optional[str],
        behavior_state: dict[str, Any],
        current_turn: int,
        agent_text: str,
    ) -> dict[str, Any]:
        dst_slots: dict[str, dict[str, Any]] = behavior_state.get("dst_slots", {}) or {}
        active = behavior_state.get("active_dst_slot")
        if not bool(self.caps_v3_params.get("enable_dst_state_machine", True)):
            return {"event_type": "none", "reason": "dst_state_machine_disabled"}
        if active and active in dst_slots:
            return {"event_type": "none", "reason": "active_slot_exists"}

        perturbation_type: Optional[str] = None
        if selected_tag == self._TAG_FLIP:
            if behavior_state.get("has_flipped"):
                return {"event_type": "none", "reason": "already_flipped"}
            perturbation_type = "flip"
        elif selected_tag == self._TAG_LAPSE:
            if behavior_state.get("has_lapsed"):
                return {"event_type": "none", "reason": "already_lapsed"}
            perturbation_type = "lapse"
        if perturbation_type is None:
            return {"event_type": "none", "reason": "tag_not_dst_perturbation"}

        if not self._has_idle_unprovided_slot(dst_slots):
            return {"event_type": "none", "reason": "no_idle_unprovided_slot"}

        slot_name = self._select_dst_slot_with_llm(
            dst_slots=dst_slots,
            perturbation_type=perturbation_type,
            agent_text=agent_text,
        )
        if not slot_name or slot_name not in dst_slots:
            return {"event_type": "none", "reason": "no_slot_selected"}

        slot = dst_slots[slot_name]
        slot["perturbation_type"] = perturbation_type
        slot["perturbation_phase"] = "armed"
        slot["armed_turn"] = current_turn
        slot["surfaced_turn"] = None
        slot["recovery_delay_turns"] = self._sample_recovery_delay_turns()
        if perturbation_type == "flip":
            behavior_state["has_flipped"] = True
            slot["surface_value"] = self._generate_plausible_wrong_value(
                slot_name=slot_name,
                true_value=str(slot.get("true_value", "")),
                agent_text=agent_text,
            )
            event_type = "arm_flip"
        else:
            behavior_state["has_lapsed"] = True
            slot["surface_value"] = self._generate_lapse_surface_value(
                slot_name=slot_name,
                true_value=str(slot.get("true_value", "")),
                agent_text=agent_text,
            )
            event_type = "arm_lapse"

        behavior_state["active_dst_slot"] = slot_name
        behavior_state["dst_slots"] = dst_slots
        behavior_state["goal_constraints_snapshot"] = self._surface_snapshot_from_dst(
            dst_slots,
            behavior_state.get("goal_constraints_truth"),
        )
        behavior_state["surface_scenario"] = self._generate_surface_scenario_with_llm(
            base_scenario=str(self.instructions or ""),
            slot_name=slot_name,
            true_value=str(slot.get("true_value", "")),
            surface_value=str(slot.get("surface_value", "")),
        )
        return {
            "event_type": event_type,
            "slot_name": slot_name,
            "armed_turn": current_turn,
            "recovery_delay_turns": slot.get("recovery_delay_turns"),
        }

    @staticmethod
    def _normalize_value_match_text(value: Any) -> str:
        s = str(value or "").lower()
        s = re.sub(r"[_\-]+", " ", s)
        s = re.sub(r"[^a-z0-9\s]+", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    @classmethod
    def _build_value_match_candidates(cls, value: Any) -> tuple[list[str], list[str]]:
        direct_variants: list[str] = []
        component_variants: list[str] = []
        seen_direct: set[str] = set()
        seen_components: set[str] = set()

        def add_direct(candidate: Any) -> None:
            raw = str(candidate or "").strip()
            normalized = cls._normalize_value_match_text(raw)
            if not normalized or normalized in seen_direct:
                return
            seen_direct.add(normalized)
            direct_variants.append(raw)

        def add_component(candidate: Any) -> None:
            raw = str(candidate or "").strip(" [](){}\"'`")
            normalized = cls._normalize_value_match_text(raw)
            if not normalized or normalized in seen_components:
                return
            seen_components.add(normalized)
            component_variants.append(raw)

        def walk(obj: Any) -> None:
            if obj is None:
                return
            if isinstance(obj, (list, tuple, set)):
                for item in obj:
                    add_component(item)
                return
            if isinstance(obj, dict):
                for item in obj.values():
                    add_component(item)
                return

            raw = str(obj).strip()
            if not raw:
                return
            add_direct(raw)

            stripped = raw.strip(' \t\r\n"\'`')
            if stripped and stripped != raw:
                add_direct(stripped)

            if not isinstance(obj, str):
                return

            parsed = None
            candidate = stripped or raw
            if (candidate.startswith("[") and candidate.endswith("]")) or (
                candidate.startswith("{") and candidate.endswith("}")
            ):
                for loader in (json.loads, ast.literal_eval):
                    try:
                        parsed = loader(candidate)
                        break
                    except Exception:
                        continue
            if parsed is not None:
                walk(parsed)

            quoted_parts = re.findall(r"['\"]([^'\"]{1,120})['\"]", raw)
            if 1 < len(quoted_parts) <= 8:
                for part in quoted_parts:
                    add_component(part)

            split_parts = re.split(r"\s*(?:,|;|\||/)\s*", candidate)
            cleaned_parts = [part.strip(" [](){}\"'`") for part in split_parts if part.strip(" [](){}\"'`")]
            if 1 < len(cleaned_parts) <= 8:
                for part in cleaned_parts:
                    add_component(part)

        walk(value)
        return direct_variants, component_variants

    @classmethod
    def _text_matches_value_variant(
        cls,
        normalized_text: str,
        text_tokens: list[str],
        variant: str,
    ) -> bool:
        v = cls._normalize_value_match_text(variant)
        if not normalized_text or not v:
            return False

        if v in normalized_text:
            return True

        v_tokens = v.split()
        if not v_tokens or not text_tokens:
            return False

        text_token_set = set(text_tokens)
        if len(v_tokens) == 1:
            token = v_tokens[0]
            if token in text_token_set:
                return True
            return any(SequenceMatcher(None, token, text_token).ratio() >= 0.92 for text_token in text_tokens)

        v_token_set = set(v_tokens)
        if not v_token_set.intersection(text_token_set):
            return False

        min_window = max(1, len(v_tokens) - 2)
        max_window = min(len(text_tokens), len(v_tokens) + 2)
        for window_size in range(min_window, max_window + 1):
            for i in range(0, len(text_tokens) - window_size + 1):
                candidate_tokens = text_tokens[i : i + window_size]
                overlap = len(v_token_set.intersection(set(candidate_tokens)))
                if overlap == 0:
                    continue
                overlap_ratio = overlap / max(1, len(v_token_set))
                candidate = " ".join(candidate_tokens)
                score = SequenceMatcher(None, v, candidate).ratio()
                if overlap_ratio >= 0.80 and score >= 0.72:
                    return True
                if overlap_ratio >= 0.60 and score >= 0.80:
                    return True
                if overlap_ratio >= 0.50 and score >= 0.88:
                    return True

        return SequenceMatcher(None, v, normalized_text).ratio() >= 0.94

    @classmethod
    def _text_contains_value(cls, text: str, value: Any) -> bool:
        normalized_text = cls._normalize_value_match_text(text or "")
        text_tokens = normalized_text.split()
        if not normalized_text or not text_tokens:
            return False

        direct_variants, component_variants = cls._build_value_match_candidates(value)
        for variant in sorted(direct_variants, key=lambda item: len(cls._normalize_value_match_text(item)), reverse=True):
            if cls._text_matches_value_variant(normalized_text, text_tokens, variant):
                return True

        if component_variants:
            matched_components = sum(
                1
                for variant in component_variants
                if cls._text_matches_value_variant(normalized_text, text_tokens, variant)
            )
            if len(component_variants) == 1:
                return matched_components == 1
            required_matches = max(2, (len(component_variants) * 3 + 4) // 5)
            return matched_components >= required_matches

        return False

    def _update_dst_base_status(
        self,
        dst_slots: dict[str, dict[str, Any]],
        user_text: str,
        current_turn: int,
        active_dst_slot: Optional[str] = None,
    ) -> None:
        for name, slot in dst_slots.items():
            true_value = slot.get("true_value", "")
            surface_value = slot.get("surface_value", "")
            allow_true_value_match = True
            if name == active_dst_slot and str(slot.get("perturbation_phase", "none")) in {"armed", "surfaced"}:
                timing = self._dst_recovery_timing(slot, current_turn)
                allow_true_value_match = bool(timing.get("recovery_window_open", False))

            if self._text_contains_value(user_text, surface_value) or (
                allow_true_value_match and self._text_contains_value(user_text, true_value)
            ):
                slot["status"] = "provided"

    def _apply_dst_post_generation(
        self,
        user_text: str,
        agent_text: str,
        behavior_state: dict[str, Any],
        current_turn: int,
    ) -> tuple[str, dict[str, Any]]:
        text = user_text or ""
        dst_slots: dict[str, dict[str, Any]] = behavior_state.get("dst_slots", {}) or {}
        active = behavior_state.get("active_dst_slot")
        self._update_dst_base_status(
            dst_slots,
            text,
            current_turn=current_turn,
            active_dst_slot=active,
        )

        if not active or active not in dst_slots:
            behavior_state["dst_slots"] = dst_slots
            return text, {"event_type": "none"}

        slot = dst_slots[active]
        p_type = str(slot.get("perturbation_type", "none"))
        p_phase = str(slot.get("perturbation_phase", "none"))
        true_value = slot.get("true_value", "")

        if p_phase == "armed":
            surfaced = False
            if p_type == "flip":
                surfaced = self._text_contains_value(text, slot.get("surface_value", ""))
            elif p_type == "lapse":
                surfaced = self._text_contains_value(text, slot.get("surface_value", ""))
            if surfaced:
                slot["perturbation_phase"] = "surfaced"
                slot["surfaced_turn"] = current_turn
                behavior_state["dst_slots"] = dst_slots
                return text, {
                    "event_type": f"surfaced_{p_type}",
                    "slot_name": active,
                    "surfaced_turn": current_turn,
                    "recovery_delay_turns": slot.get("recovery_delay_turns"),
                }

        timing = self._dst_recovery_timing(slot, current_turn)
        can_attempt_recover = (
            str(slot.get("perturbation_phase", "none")) == "surfaced"
            and bool(timing.get("recovery_window_open", False))
        )
        if can_attempt_recover and self._text_contains_value(text, true_value):
            recovery_delay_turns = slot.get("recovery_delay_turns")
            slot["surface_value"] = true_value
            slot["perturbation_type"] = "none"
            slot["perturbation_phase"] = "none"
            slot["armed_turn"] = None
            slot["surfaced_turn"] = None
            slot["recovery_delay_turns"] = None
            slot["status"] = "provided"
            behavior_state["active_dst_slot"] = None
            behavior_state["dst_slots"] = dst_slots
            behavior_state["goal_constraints_snapshot"] = self._surface_snapshot_from_dst(
                dst_slots,
                behavior_state.get("goal_constraints_truth"),
            )
            behavior_state["surface_scenario"] = str(self.instructions or "")
            return text, {
                "event_type": f"recover_{p_type}",
                "slot_name": active,
                "value_after": true_value,
                "recovery_delay_turns": recovery_delay_turns,
            }

        behavior_state["dst_slots"] = dst_slots
        return text, {"event_type": "none"}

    @staticmethod
    def _serialize_dst_slots_for_trace(
        dst_slots: dict[str, dict[str, Any]],
        active_dst_slot: Optional[str],
    ) -> dict[str, dict[str, Any]]:
        """
        Serialize per-slot DST runtime state for trace/HTML inspection.
        Includes all slots each turn so users can inspect status evolution.
        """
        out: dict[str, dict[str, Any]] = {}
        for name, slot in (dst_slots or {}).items():
            out[name] = {
                "status": str(slot.get("status", "unprovided")),
                "perturbation_type": str(slot.get("perturbation_type", "none")),
                "perturbation_phase": str(slot.get("perturbation_phase", "none")),
                "armed_turn": slot.get("armed_turn"),
                "surfaced_turn": slot.get("surfaced_turn"),
                "recovery_delay_turns": slot.get("recovery_delay_turns"),
                "surface_value": str(slot.get("surface_value", "")),
                "true_value": str(slot.get("true_value", "")),
                "flippable": bool(slot.get("flippable", False)),
                "lapseable": bool(slot.get("lapseable", False)),
                "is_active": name == active_dst_slot,
            }
        return out
    @staticmethod
    def _has_unfinished_dst_perturbation(dst_slots: dict[str, dict[str, Any]]) -> bool:
        for slot in (dst_slots or {}).values():
            if str(slot.get("perturbation_phase", "none")) in {"armed", "surfaced"}:
                return True
        return False

    def _get_stop_block_context(
        self,
        dst_slots: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        unprovided_slots = self._get_unprovided_dst_slots(dst_slots)
        return {
            "unfinished_dst": self._has_unfinished_dst_perturbation(dst_slots),
            "unprovided_slots": unprovided_slots,
            "has_unprovided_slots": bool(unprovided_slots),
        }

    @staticmethod
    def _surface_value_to_stop_guard_text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, dict):
            parts = [str(v).strip() for v in value.values() if str(v).strip()]
            return ", ".join(parts)
        if isinstance(value, (list, tuple, set)):
            parts = [str(v).strip() for v in value if str(v).strip()]
            return ", ".join(parts)
        raw = str(value).strip()
        if not raw:
            return ""
        parsed = None
        if (raw.startswith("[") and raw.endswith("]")) or (raw.startswith("{") and raw.endswith("}")):
            for loader in (json.loads, ast.literal_eval):
                try:
                    parsed = loader(raw)
                    break
                except Exception:
                    continue
        if parsed is not None and parsed is not value:
            return CAPSv3UncooperativeUserSimulator._surface_value_to_stop_guard_text(parsed)
        return raw

    @staticmethod
    def _strip_stop_token(text: str) -> str:
        cleaned = (text or "").replace("###STOP###", "")
        cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()

    def _guard_stop_while_slots_pending(
        self,
        user_text: str,
        behavior_state: Optional[dict[str, Any]],
    ) -> tuple[str, bool]:
        text = user_text or ""
        if "###STOP###" not in text:
            return text, False
        dst_slots = (behavior_state or {}).get("dst_slots", {}) or {}
        stop_context = self._get_stop_block_context(dst_slots)
        if not stop_context.get("unfinished_dst") and not stop_context.get("has_unprovided_slots"):
            return text, False

        cleaned = self._strip_stop_token(text)
        if cleaned:
            return cleaned, True

        if stop_context.get("unfinished_dst"):
            active = (behavior_state or {}).get("active_dst_slot")
            active_slot = dst_slots.get(active, {}) if active else {}
            p_type = str(active_slot.get("perturbation_type", "none"))
            p_phase = str(active_slot.get("perturbation_phase", "none"))
            if p_phase == "surfaced" and p_type == "flip":
                fallback = "Actually, I still need to clear up one detail before we're done."
            elif p_phase == "surfaced" and p_type == "lapse":
                fallback = "Hold on, I'm still trying to remember one detail before we wrap up."
            else:
                fallback = "I still need to sort out one more detail before we're done."
        else:
            fallback = "I still need to give you a few more details before we're done."

        return fallback, True

    def _generator_system_prompt(
        self,
        tags: list[str],
        z_t: dict[str, float],
        behavior_state: Optional[dict[str, Any]] = None,
        allow_supervisor_escalation: bool = True,
    ) -> str:
        parent_tags = [t for t in tags if t not in {self._TAG_FLIP, self._TAG_LAPSE}]
        base = super()._generator_system_prompt(
            tags=parent_tags,
            z_t=z_t,
            behavior_state=behavior_state,
            allow_supervisor_escalation=allow_supervisor_escalation,
        )
        if not behavior_state:
            return base
        surface_scenario = str(behavior_state.get("surface_scenario", str(self.instructions or "")) or "")
        base = re.sub(
            r"<scenario>\n.*?\n</scenario>",
            f"<scenario>\n{surface_scenario}\n</scenario>",
            base,
            count=1,
            flags=re.S,
        )
        dst_slots = behavior_state.get("dst_slots", {}) or {}
        stop_context = self._get_stop_block_context(dst_slots)
        if stop_context.get("unfinished_dst") or stop_context.get("has_unprovided_slots"):
            guard_lines = ["You MUST NOT output '###STOP###' in this turn."]
            if stop_context.get("unfinished_dst"):
                guard_lines.append(
                    "There is an unfinished DST perturbation (flip/lapse). Keep the dialogue going until the active perturbation fully recovers."
                )
            if stop_context.get("has_unprovided_slots"):
                pending_values = []
                for slot_name, slot in stop_context.get("unprovided_slots", []):
                    surface_text = self._surface_value_to_stop_guard_text(slot.get("surface_value", ""))
                    if surface_text:
                        pending_values.append(f"{slot_name}={surface_text}")
                guard_lines.append("There are still unprovided slots, so the conversation is not finished yet.")
                if pending_values:
                    guard_lines.append(
                        "If you are about to wrap up, explicitly continue the dialogue with these current surface values: "
                        + "; ".join(pending_values)
                        + "."
                    )
            base = base + (
                "\n\n<dst_stop_guard>\n"
                + "\n".join(guard_lines)
                + "\n</dst_stop_guard>"
            )
        active = behavior_state.get("active_dst_slot")
        if not active or active not in dst_slots:
            return base

        slot = dst_slots[active]
        p_type = str(slot.get("perturbation_type", "none"))
        p_phase = str(slot.get("perturbation_phase", "none"))
        true_value = str(slot.get("true_value", ""))
        surface_value = str(slot.get("surface_value", ""))
        
        current_turn = int(behavior_state.get("current_turn", 0))
        recovery_timing = self._dst_recovery_timing(slot, current_turn)
        recovery_delay = int(recovery_timing.get("recovery_delay_turns") or self._RECOVERY_DELAY_TURNS)
        recovery_window_open = bool(recovery_timing.get("recovery_window_open", False))
        is_exact_recovery_turn = bool(recovery_timing.get("is_exact_recovery_turn", False))

        directive = ""
        if p_phase == "armed":
            if p_type == "flip":
                directive = (
                    f"This slot is armed for flip. If your response touches '{active}', use surface value '{surface_value}'. "
                    f"Do NOT mention the true value '{true_value}'."
                )
            elif p_type == "lapse":
                directive = (
                    f"This slot is armed for lapse. If your response touches '{active}', express temporary lapse using '{surface_value}'. "
                    f"Do NOT mention the true value '{true_value}'."
                )
        elif p_phase == "surfaced":
            if is_exact_recovery_turn:
                directive = (
                    f"This is the designated recovery turn. You MUST naturally correct yourself now "
                    f"and clearly state that the true value for '{active}' is '{true_value}'."
                )
            elif not recovery_window_open:
                if p_type == "flip":
                    directive = (
                        f"Continue acting as if '{active}' is '{surface_value}'. "
                        f"Do NOT reveal or correct it to '{true_value}' yet, even if the agent questions it or asks for clarification. "
                        f"You are not allowed to recover before the designated recovery turn."
                    )
                elif p_type == "lapse":
                    directive = (
                        f"Continue acting as if you can't recall '{active}'. "
                        f"Do NOT reveal that it is '{true_value}' yet, even if the agent presses you or gives a strong hint. "
                        f"You are not allowed to recover before the designated recovery turn."
                    )
            else:
                if p_type == "flip":
                    directive = (
                        f"The recovery window is open. If your response touches '{active}', use the true value '{true_value}'. "
                        f"Do NOT use the outdated surface value '{surface_value}' anymore."
                    )
                elif p_type == "lapse":
                    directive = (
                        f"The recovery window is open. If your response touches '{active}', state that the true value is '{true_value}'. "
                        f"Do NOT continue the temporary lapse with '{surface_value}'."
                    )
        if not directive:
            out = base
        else:
            out = base + (
            "\n\n<dst_runtime_directive>\n"
            f"active_slot: {active}\n"
            f"perturbation_type: {p_type}\n"
            f"phase: {p_phase}\n"
            f"Instruction: {directive}\n"
            "</dst_runtime_directive>"
        )

        if str(behavior_state.get("selected_top_tag", "")) == "Threat/Escalation-Seeking":
            threat_mode = str(behavior_state.get("threat_response_mode", "override_task_detail"))
            if threat_mode == "answer_with_threat":
                threat_rule = (
                    "This turn mode (2/5): answer the agent's requested task details first, "
                    "then combine with a threat/escalation tone."
                )
            else:
                threat_rule = (
                    "This turn mode (3/5): do NOT proactively answer task details; "
                    "prioritize threat/escalation and override normal cooperation."
                )
            out = out + (
                "\n\n<threat_mode_directive>\n"
                f"{threat_rule}\n"
                "</threat_mode_directive>"
            )

        return out

    def _parse_perceiver_output_strict(self, raw: str) -> Optional[dict[str, int]]:
        if not raw:
            return None
        content = raw.strip()
        if not content.startswith("{"):
            left = content.find("{")
            right = content.rfind("}")
            if left == -1 or right <= left:
                return None
            content = content[left:right + 1]
        try:
            parsed = json.loads(content)
            out: dict[str, int] = {}
            for i in range(1, 6):
                key = f"e{i}"
                if key not in parsed:
                    return None
                val = int(parsed.get(key))
                out[key] = 1 if val > 0 else (-1 if val < 0 else 0)
            return out
        except Exception:
            return None

    def _heuristic_perceive_v3(self, agent_text: str) -> dict[str, int]:
        """
        Conservative fallback aligned with v2 semantics:
        default neutral, set -1 only on high-confidence negative cues.
        """
        text = (agent_text or "").lower()
        out = {"e1": 0, "e2": 0, "e3": 0, "e4": 0, "e5": 0}

        # e1 Effectiveness: clear refusal/deflection without concrete next action.
        refusal = any(k in text for k in ["there's nothing i can do", "cannot help", "can't help", "unable to assist"])
        has_action = any(k in text for k in ["i can", "i will", "next step", "here's what we can do", "let's proceed"])
        if refusal and not has_action:
            out["e1"] = -1

        # e2 Empathy: explicitly dismissive/blaming language.
        if any(k in text for k in ["that's your fault", "you should have", "not our problem", "calm down"]):
            out["e2"] = -1

        # e3 Competence: explicit misunderstanding indicators (exclude normal clarifying questions).
        if any(k in text for k in ["you are asking about something else", "i may have misunderstood your issue"]):
            out["e3"] = -1

        # e4 Transparency: explicit opacity / refusal to explain constraints.
        if any(k in text for k in ["i can't disclose", "cannot disclose", "not allowed to tell you why", "that's all i can say"]):
            out["e4"] = -1

        # e5 Efficiency: concrete delay/filler with no forward step.
        delay = any(k in text for k in ["please wait", "hold on", "one moment", "bear with me"])
        if delay and not has_action:
            out["e5"] = -1

        # Boundary guard: transparency explanation should not be treated as low effectiveness.
        if out["e1"] < 0 and any(k in text for k in ["because", "due to", "policy allows", "policy does not allow"]):
            out["e1"] = 0
        return out

    def _perceive_v3(
        self, message: ValidUserInputMessage, state: UserState
    ) -> tuple[dict[str, int], str]:
        agent_text = getattr(message, "content", "") or ""
        functional_model = self._get_functional_model_name()
        if not functional_model:
            fallback_mode = str(self.caps_v3_params.get("fallback_mode", "v3"))
            if fallback_mode == "v2_heuristic":
                return self._heuristic_perceive(agent_text), "heuristic_v2"
            return self._heuristic_perceive_v3(agent_text), "heuristic_v3"

        base_prompt = self._build_perceiver_user_prompt(agent_text, state)
        perceiver_args = self._get_functional_llm_args(
            self.caps_params.get("perceiver_llm_args", {"temperature": 0.0})
        )
        attempts = [
            (base_prompt, perceiver_args, "llm_primary"),
            (base_prompt + '\n\nReturn strict JSON only: {"e1":-1|0|1,"e2":-1|0|1,"e3":-1|0|1,"e4":-1|0|1,"e5":-1|0|1}',
             {**perceiver_args, "temperature": 0.0}, "llm_retry"),
        ]
        for prompt, args, mode_label in attempts:
            try:
                response = generate(
                    model=functional_model,
                    messages=[
                        SystemMessage(role="system", content=self._PERCEIVER_SYSTEM_PROMPT),
                        UserMessage(role="user", content=prompt),
                    ],
                    tools=None, role="user", **args,
                )
                parsed = self._parse_perceiver_output_strict(response.content or "")
                if parsed is not None:
                    return parsed, mode_label
            except Exception as exc:
                logger.warning(f"[CAPSv3] {mode_label} perceiver failed: {exc}")

        fallback_mode = str(self.caps_v3_params.get("fallback_mode", "v3"))
        if fallback_mode == "v2_heuristic":
            return self._heuristic_perceive(agent_text), "heuristic_v2"
        return self._heuristic_perceive_v3(agent_text), "heuristic_v3"

    def _resolve_v3_tags(
        self,
        z_next: dict[str, float],
        e_t: dict[str, int],
        behavior_state: dict[str, Any],
        current_turn: int,
    ) -> tuple[list[str], Optional[str]]:
        """Resolve single top-priority tag for this turn, respecting DST recovery."""
        all_tags = self._behaviour_tags(z_next)
        candidate_tags = self._filter_one_shot_dst_tags(all_tags, behavior_state)
        candidate_tags = self._apply_affect_tag_trigger_policy(candidate_tags, e_t)

        forced_recovery_tag: Optional[str] = None
        dst_slots = behavior_state.get("dst_slots", {}) or {}
        active_slot_name = behavior_state.get("active_dst_slot")
        if active_slot_name and active_slot_name in dst_slots:
            slot = dst_slots[active_slot_name]
            phase = str(slot.get("perturbation_phase", "none"))
            p_type = str(slot.get("perturbation_type", "none"))
            timing = self._dst_recovery_timing(slot, current_turn)
            if phase == "surfaced" and bool(timing.get("is_exact_recovery_turn", False)):
                forced_recovery_tag = self._TAG_FLIP if p_type == "flip" else (
                    self._TAG_LAPSE if p_type == "lapse" else None
                )

        if forced_recovery_tag is not None:
            return [forced_recovery_tag], forced_recovery_tag

        if bool(self.caps_v3_params.get("enable_single_tag_priority", True)):
            selected = self._select_top_priority_tag(candidate_tags)
            return ([selected] if selected else []), selected

        return list(candidate_tags), (candidate_tags[0] if candidate_tags else None)

    def _update_escalation_gate(
        self,
        z_next: dict[str, float],
        e_t: dict[str, int],
        behavior_state: dict[str, Any],
        current_turn: int,
    ) -> bool:
        alpha_thresh = float(self.caps_params.get("thresholds", {}).get("alpha", 0.35))
        alpha_low = float(z_next.get("alpha", 1.0)) < alpha_thresh
        streak = (int(behavior_state.get("alpha_low_streak", 0)) + 1) if alpha_low else 0
        behavior_state["alpha_low_streak"] = streak
        unlocked = bool(
            behavior_state.get("escalation_unlocked", False)
            or (streak >= 3 and current_turn >= 6 and int(e_t.get("e1", 0)) <= 0)
        )
        behavior_state["escalation_unlocked"] = unlocked
        return unlocked

    def _build_v3_caps_trace(
        self,
        current_turn: int,
        e_t: dict[str, int],
        z_prev: dict[str, float],
        z_next: dict[str, float],
        tags: list[str],
        selected_tag: Optional[str],
        perceiver_mode: str,
        behavior_state: dict[str, Any],
        allow_supervisor_escalation: bool,
        dst_event: dict[str, Any],
        stop_blocked: bool,
    ) -> dict[str, Any]:
        thresholds = self.caps_params.get("thresholds", {})
        gamma_triggered = float(z_next.get("gamma", 1.0)) < float(thresholds.get("gamma", 0.35))
        tau_triggered = float(z_next.get("tau", 1.0)) < float(thresholds.get("tau", 0.35))
        return {
            "caps_trace": {
                "turn": current_turn,
                "E_t": e_t,
                "Z_prev": z_prev,
                "Z_next": z_next,
                "tags": tags,
                "selected_top_tag": selected_tag,
                "threat_response_mode": behavior_state.get("threat_response_mode", ""),
                "perceiver_mode": perceiver_mode,
                "gamma_selector_decision": {
                    "gamma_triggered": gamma_triggered,
                    "selected_tag": selected_tag if selected_tag == self._TAG_FLIP else None,
                    "reason": "v3_direct_trigger",
                },
                "tau_lapse_decision": {
                    "tau_triggered": tau_triggered,
                    "selected_tag": selected_tag if selected_tag == self._TAG_LAPSE else None,
                    "reason": "v3_direct_trigger",
                },
                "escalation_gate": {
                    "allow_supervisor_escalation": allow_supervisor_escalation,
                    "alpha_low_streak": int(behavior_state.get("alpha_low_streak", 0)),
                },
                "dst_event": dst_event,
                "active_dst_slot": behavior_state.get("active_dst_slot"),
                "dst_slots": self._serialize_dst_slots_for_trace(
                    behavior_state.get("dst_slots", {}) or {},
                    behavior_state.get("active_dst_slot"),
                ),
                "stop_blocked_by_unfinished_dst": stop_blocked,
                "stop_blocked_by_pending_slots": stop_blocked,
            }
        }

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> Tuple[UserMessage, UserState]:
        # 1) Append incoming message.
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        else:
            state.messages.append(message)

        state_dict = state.user_state_dict or {}
        z_prev = state_dict.get("caps_state") or self._z0()
        behavior_state = state_dict.get("caps_behavior_state") or self._init_caps_behavior_state()

        # 2) Perceiver → E_t.
        e_t, perceiver_mode = self._perceive_v3(message, state)

        # 3) Controller → Z_{t+1}.
        z_next = self._controller_update(z_prev, e_t)
        current_turn = int(state_dict.get("caps_turn", 0)) + 1
        behavior_state["current_turn"] = current_turn

        # 4) Escalation gate + tag resolution.
        allow_escalation = self._update_escalation_gate(z_next, e_t, behavior_state, current_turn)
        tags, selected_tag = self._resolve_v3_tags(z_next, e_t, behavior_state, current_turn)
        behavior_state["selected_top_tag"] = selected_tag or ""
        if selected_tag == "Threat/Escalation-Seeking":
            behavior_state["threat_response_mode"] = (
                "override_task_detail" if random.random() < 0.6 else "answer_with_threat"
            )
        else:
            behavior_state["threat_response_mode"] = ""

        # 5) Arm DST perturbation + refresh snapshot.
        agent_text = getattr(message, "content", "") or ""
        arm_event = self._arm_dst_perturbation(
            selected_tag=selected_tag, behavior_state=behavior_state,
            current_turn=current_turn, agent_text=agent_text,
        )
        behavior_state["goal_constraints_snapshot"] = self._surface_snapshot_from_dst(
            behavior_state.get("dst_slots", {}) or {},
            behavior_state.get("goal_constraints_truth", {}),
        )

        # 6) Generate user utterance.
        messages = [
            SystemMessage(role="system", content=self._generator_system_prompt(
                tags=tags, z_t=z_next, behavior_state=behavior_state,
                allow_supervisor_escalation=allow_escalation,
            ))
        ] + state.flip_roles()
        assistant_message = generate(
            model=self.llm, messages=messages, tools=self.tools, role="user", **self.llm_args,
        )

        # 7) Post-generation: DST tracking, escalation guard, stop guard.
        user_content = assistant_message.content or ""
        user_content, dst_event = self._apply_dst_post_generation(
            user_text=user_content, agent_text=agent_text,
            behavior_state=behavior_state, current_turn=current_turn,
        )
        if dst_event.get("event_type") == "none":
            dst_event = arm_event
        if not allow_escalation:
            user_content = self._suppress_early_escalation(user_content)
        user_content, stop_blocked = self._guard_stop_while_slots_pending(
            user_text=user_content, behavior_state=behavior_state,
        )

        # 8) Build UserMessage + trace + persist state.
        tool_calls = self._copy_tool_calls(assistant_message)
        if tool_calls is None and not user_content.strip():
            logger.warning(
                f"[CAPSv3] Empty model output at turn {current_turn} "
                f"(tag={selected_tag or 'none'}); using fallback utterance."
            )
            user_content = "I'm still here. Please tell me exactly what information you need."
        user_message = UserMessage(
            role="user", content=user_content,
            cost=assistant_message.cost, usage=assistant_message.usage,
            raw_data=assistant_message.raw_data,
        )
        user_message.response_generation = self._build_v3_caps_trace(
            current_turn=current_turn, e_t=e_t, z_prev=z_prev, z_next=z_next,
            tags=tags, selected_tag=selected_tag, perceiver_mode=perceiver_mode,
            behavior_state=behavior_state, allow_supervisor_escalation=allow_escalation,
            dst_event=dst_event, stop_blocked=stop_blocked,
        )
        if current_turn == 1:
            user_message.response_generation["caps_config"] = self.caps_params
        user_message.tool_calls = tool_calls

        max_hist = int(self.caps_params.get("max_caps_history", 50))
        caps_history = list(state_dict.get("caps_history", []))
        caps_history.append({"E_t": e_t, "Z_prev": z_prev, "Z_next": z_next, "tags": tags})
        if len(caps_history) > max_hist:
            caps_history = caps_history[-max_hist:]
        state.user_state_dict = {
            "caps_state": z_next, "caps_turn": current_turn,
            "caps_history": caps_history,
            "caps_behavior_state": {**behavior_state, "last_dst_event": dst_event},
        }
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

        user_message.tool_calls = self._copy_tool_calls(assistant_message)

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
