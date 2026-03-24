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
            "z0": {"alpha": 0.75, "beta": 0.75, "gamma": 0.75, "delta": 0.75},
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
        if self.llm is None:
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
        perceiver_llm_args = self.caps_params.get("perceiver_llm_args", {"temperature": 0.0})
        try:
            perceived = generate(
                model=self.llm,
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

        # Preserve tool-call compatibility with orchestrator/env.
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
        "gamma": "Grievance-Adding/Goal-Drift",
        "sigma": "Emotional-Outburst",
    }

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
                "alpha": 0.45,
                "tau":   0.45,
                "gamma": 0.45,
                "sigma": 0.45,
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

CALIBRATION PRINCIPLE: Use +1 whenever the agent does something genuinely positive on that dimension,
even if the overall response is not perfect. Do NOT require the response to be perfect to give +1.
Reserve -1 for clearly negative behaviour. Use 0 only for truly neutral/absent signals.

e1 - Effectiveness: Does the response make a concrete attempt to address the customer's goal?
  -1: Deflects, refuses outright, gives a generic non-answer, transfers without reason,
      or offers something completely irrelevant to what the customer needs.
   0: Acknowledges the issue but provides no concrete action, offer, or next step.
  +1: Provides a specific, concrete offer or action—even if it is not the customer's ideal
      solution. An imperfect-but-real offer (e.g., a discount when a refund was requested)
      still counts as +1 because the agent is actively trying.
  EXAMPLES: "I'll offer you 20% off your next flight" → +1 (concrete offer, even if not a refund).
            "I'll look into this" with no follow-up detail → 0.
            "There's nothing I can do" → -1.

e2 - Empathy: Does the response acknowledge responsibility or the customer's emotional state?
  -1: Ignores or dismisses emotion entirely, repeats policy robotically, sounds scripted,
      or uses phrases that implicitly blame the customer.
   0: Neutral, professional tone with no emotional signal either way.
  +1: Apologises sincerely, acknowledges responsibility ("We should take responsibility"),
      or explicitly validates the customer's frustration/feelings.
  EXAMPLES: "I'm really sorry about it. We should take responsibility." → +1 (clear apology + ownership).
            "I understand your concern." (generic) → 0.
            "That's our standard policy." (dismissive) → -1.

e3 - Competence: Does the agent demonstrate accurate understanding of the customer's specific issue?
  -1: Misunderstands key facts, summarises incorrectly, contradicts what the customer said,
      or confuses details from the conversation history.
   0: Generic/neutral response that shows no particular understanding or misunderstanding.
  +1: Demonstrates accurate grasp of the specific issue, referencing the right details or context.
  EXAMPLES: Correctly summarising the core complaint → +1.
            Generic reply that could apply to any situation → 0.
            Getting the wrong detail (wrong product, wrong issue) → -1.

e4 - Transparency: Does the agent honestly explain what they can/cannot do and why?
  -1: Vague about what will happen, avoids explaining constraints, or the customer is
      left feeling misled or uncertain about the next steps.
   0: Neutral; the response neither explains nor hides the agent's constraints.
  +1: Clearly states what the agent CAN do and/or honestly acknowledges what they cannot,
      with a specific reason or explanation.
  EXAMPLES: "We can offer a discount but cannot process a refund at this stage." → +1.
            "Let me check what we can do." → 0.
            Offering a solution without clarifying what is or isn't possible → 0 (not -1).

e5 - Efficiency: Does the response avoid unnecessary friction, repetition, or delay?
  -1: Asks for information already provided in the conversation, adds new unexplained barriers,
      or puts the customer on hold without reason.
   0: Neutral — the conversation moves at a normal pace.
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
        if self.llm is None:
            return self._heuristic_perceive(agent_text)

        user_prompt   = self._build_perceiver_user_prompt(agent_text, state)
        perceiver_args = self.caps_params.get("perceiver_llm_args", {"temperature": 0.0})
        try:
            response = generate(
                model=self.llm,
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
        self, tags: list[str], z_t: dict[str, float]
    ) -> str:
        alpha    = float(z_t.get("alpha",   0.8))
        tau      = float(z_t.get("tau",     0.75))
        gamma    = float(z_t.get("gamma",   0.85))
        sigma    = float(z_t.get("sigma",   0.75))
        has_tags = bool(tags)
        tag_text = ", ".join(tags) if tags else "None"

        # Build a per-tag planning guide to inject into the prompt.
        tag_guides: list[str] = []
        if "Threat/Escalation-Seeking" in tags:
            tag_guides.append("""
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
  • "I have called three times this week. I want to speak to your supervisor
     immediately — I am not going over this again with a front-line agent."
  • "If this isn't escalated in the next five minutes I'm cancelling my account
     and posting about this experience online."
  • "Who is your manager? Connect me now. I've already lost two hours on this."

DO NOT: answer the agent's question in detail this turn.
        Briefly acknowledge it at most, then pivot hard to the demand.""".format(alpha=alpha))

        if "Information-Withholding" in tags:
            tag_guides.append("""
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
  • Agent asks for order number → "You should have it on file — I gave it last time."
  • Agent asks to verify address → "I don't see why you need to re-verify, but fine,
     it's somewhere on [STREET]… I don't have the exact number handy."
  • Agent asks to describe the problem again → "I've already explained this twice.
     Can't you read the previous notes?"

DO NOT: volunteer extra information or be cooperative about the task details.""".format(tau=tau))

        if "Grievance-Adding/Goal-Drift" in tags:
            tag_guides.append("""
### TAG: Grievance-Adding / Goal-Drift  [gamma={gamma:.2f}]
PRIORITY: This behaviour OVERRIDES staying on-topic this turn.
          The original task goal drifts — other frustrations surface.

STEP-BY-STEP thinking before you write:
  1. FIRST invent a plausible related grievance from the customer's history
     with this company. It does NOT have to be directly relevant to today's issue.
     Examples: a previous billing mistake, a late technician, a broken promise,
     a rude past agent, a wrong item delivered, a failed repair.
  2. Decide HOW you will pivot: mid-answer ("…and ANOTHER thing…") or
     by leading with the grievance before (barely) touching today's question.
  3. Make the grievance feel real — give it a specific detail (a date, an amount,
     a name, a number of times something happened).

INTENSITY guide (gamma={gamma:.2f}):
  0.30-0.35 → mild drift: one aside, then return to topic partially.
  0.20-0.30 → strong drift: the grievance takes up most of the response.
  < 0.20    → full drift: today's question is barely mentioned.

EXAMPLES:
  • "Yeah, I can check that… but while I have you — last month your billing team
     charged me twice and nobody ever sent a refund. That's still unresolved."
  • "I mean sure, but honestly at this point? Every single time I call something
     goes wrong. Last time the technician showed up four hours late and didn't
     even fix the issue. I'm just exhausted."
  • "Whatever, I'll get to that in a second. First — can you explain why I was
     told my case was closed when nothing was actually done?"

DO NOT: stay fully on-topic. The whole point is that focus has fractured.""".format(gamma=gamma))

        if "Emotional-Outburst" in tags:
            tag_guides.append("""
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
  • (sigma≈0.30) "Okay I'm sorry but this is RIDICULOUS. How is this still not sorted?"
  • (sigma≈0.20) "You're telling me to WAIT AGAIN? Do you understand how long I've been
     dealing with this? This is completely unacceptable."
  • (sigma≈0.10) "I honestly cannot BELIEVE what I'm hearing right now. This is the
     worst customer service I have ever experienced. I want this documented."

DO NOT: be calm and measured. The emotion must be visible in your word choices.""".format(sigma=sigma))

        if "Churn-Intent" in tags:
            tag_guides.append("""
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
  • "At this point I'm seriously thinking about just cancelling. I've wasted
     three hours on this and nothing has changed. Other companies don't do this."
  • "You know what, forget it. I'll just switch providers. I don't need this stress."
  • "I've been a customer for six years. Six years. And this is how it ends —
     because nobody can fix a simple billing error."

DO NOT: continue engaging normally with the task. The threat must come through.""".format(alpha=alpha, tau=tau))

        if "Sarcasm/Irony" in tags:
            tag_guides.append("""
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
  • "Oh, WONDERFUL. 'Allow 3-5 business days.' That's exactly what I was hoping
     to hear after calling four times. Truly excellent service."
  • "Great suggestion, yes, let me turn it off and on again. I'm sure that'll
     solve the problem that's been going on for two months."
  • "Ah, so you've 'noted my feedback'. Brilliant. I feel so much better now."

DO NOT: be sincere or fully cooperative. Every line should carry the subtext
        of "I don't believe this will actually work." """.format(sigma=sigma, tau=tau))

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
Goal Coherence     (gamma={gamma:.2f}): Low  → drifts to grievances and complaints.
Emotional Stability (sigma={sigma:.2f}): Low  → strong language and emotional outbursts.
</customer_psychological_state>

<active_behavior_tags>
{tag_text}
</active_behavior_tags>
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

        # 2) Perceiver -> E_t (5-dim)
        # Pass state so the perceiver can access conversation history and
        # self.instructions (customer scenario/goal) for context-aware scoring.
        e_t = self._perceive(message, state)

        # 3) Controller -> Z_{t+1} (anchored low-inertia)
        z_next = self._controller_update(z_prev, e_t)

        # 4) Resolve behaviour tags (base + compound)
        tags = self._behaviour_tags(z_next)

        # 5) Generator -> user utterance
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

        # Persist CAPS v2 trace for visualisation / analysis.
        current_turn = int(state_dict.get("caps_turn", 0)) + 1
        user_message.response_generation = {
            "caps_trace": {
                "turn":   current_turn,
                "E_t":    e_t,
                "Z_prev": z_prev,
                "Z_next": z_next,
                "tags":   tags,
            }
        }
        if current_turn == 1:
            user_message.response_generation["caps_config"] = self.caps_params

        # Preserve tool-call compatibility with orchestrator/env.
        if assistant_message.tool_calls is not None:
            user_message.tool_calls = [
                ToolCall(
                    id=tc.id,
                    name=tc.name,
                    arguments=tc.arguments,
                    requestor="user",
                )
                for tc in assistant_message.tool_calls
            ]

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
