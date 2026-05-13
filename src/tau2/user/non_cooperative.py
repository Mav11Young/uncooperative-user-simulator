import json
import os
import random
from typing import Any, List, Dict, Set, Tuple, Union, Optional
from loguru import logger
from dotenv import load_dotenv

from tau2.environment.tool import Tool
from tau2.data_model.tasks import UserInstructions, StructuredUserInstructions
from tau2.utils.llm_utils import generate
from tau2.data_model.message import SystemMessage, UserMessage, AssistantMessage

# Load environment variables
load_dotenv()

# Configuration
API_KEY = os.getenv("API_KEY")
API_BASE = os.getenv("API_BASE")
# Functional LLM for non-cooperative modules:
# - prefer FUNCTIONAL_MODEL (explicit control)
# - fallback to USER_MODEL_NAME (align with user-side vLLM by default)
# - fallback to AGENT_MODEL_NAME (legacy shell/slurm fallback)
# - fallback to MODEL
# - default to qwen3-moe-30b
MODEL = os.getenv(
    "FUNCTIONAL_MODEL",
    os.getenv(
        "USER_MODEL_NAME",
        os.getenv("AGENT_MODEL_NAME", os.getenv("MODEL", "qwen3-moe-30b")),
    ),
)

# Persona Hub Path - using relative path from project root
PERSONA_HUB_PATH = os.path.join(os.getcwd(), "persona-hub", "data", "persona.jsonl")


def _merge_llm_args(llm_args: Optional[dict[str, Any]] = None, **overrides: Any) -> dict[str, Any]:
    args = dict(llm_args or {})
    args.update({k: v for k, v in overrides.items() if v is not None})
    return args


# =============================================================================
# Information Sharding & Dialogue State Tracker (DST)
# =============================================================================
# Following the paper's §B.2 and §3.2:
#   - shard_user_goal(): splits user goal into atomic information pieces
#   - DialogueStateTracker: tracks which pieces have been conveyed per turn
#   - Rest Provider: augments utterance with remaining pieces when dialog ends
#   - Ending Verifier: prevents premature termination
# =============================================================================

def shard_user_goal(
    user_instructions: UserInstructions,
    model: str = MODEL,
    llm_args: Optional[dict[str, Any]] = None,
) -> List[str]:
    """
    Split user goal into atomic information pieces for DST tracking.
    
    For τ-bench (unstructured text goals), uses LLM sharding following
    Laban et al. (2025). Each piece should be a single fact, constraint,
    or intent that the user needs to convey during the dialogue.
    """
    goal_text = ""
    if isinstance(user_instructions, StructuredUserInstructions):
        goal_text = str(user_instructions)
    else:
        goal_text = str(user_instructions)

    prompt = f"""You are an information extraction expert for task-oriented dialogues.

Given a user's goal description for a customer service interaction, break it down into 
individual, atomic "information pieces" — each representing ONE fact, constraint, intent, 
or request that the user needs to communicate to the agent during the conversation.

[User Goal]
{goal_text}

Rules:
1. Each piece should be self-contained and represent exactly ONE piece of information.
2. Include: user identity info, specific requests, constraints, preferences, conditions.
3. Do NOT include meta-instructions about HOW to communicate (e.g., "be polite").
4. Do NOT duplicate information across pieces.
5. Keep each piece concise (one short sentence or phrase).
6. Order pieces roughly by the order they would naturally come up in conversation.

Output Format:
Return ONLY a JSON list of strings. Each string is one information piece.
Example: ["User ID is john_doe_123", "Wants to cancel flight reservation XYZ", "Reason for cancellation is change of plan", "Prefers refund to original payment method"]"""

    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are an information extraction expert."),
                UserMessage(role="user", content=prompt),
            ],
            response_format={"type": "json_object"},
            role="user",
            **_merge_llm_args(llm_args),
        )
        content = response.content.strip()
        result = json.loads(content)

        pieces: List[str] = []
        if isinstance(result, list):
            pieces = [str(p) for p in result]
        elif isinstance(result, dict):
            for val in result.values():
                if isinstance(val, list):
                    pieces = [str(p) for p in val]
                    break

        if not pieces:
            logger.warning("Failed to shard user goal into pieces. Falling back to single piece.")
            return [goal_text]

        logger.info(f"Sharded user goal into {len(pieces)} information pieces.")
        logger.debug(f"Information pieces: {pieces}")
        return pieces

    except Exception as e:
        logger.error(f"Error sharding user goal: {e}")
        return [goal_text]


class DialogueStateTracker:
    """
    Tracks which information pieces from the user goal have been conveyed
    during the dialogue. Implements the DST from the paper's §B.2.
    
    Key responsibilities:
    - update(): after each user utterance, identify newly conveyed pieces
    - augment_with_remaining(): when dialog is ending, inject missing pieces
    - check_ending(): verify if it's appropriate to end the conversation
    """

    def __init__(self, information_pieces: List[str], model: str = MODEL, llm_args: Optional[dict[str, Any]] = None):
        self.all_pieces = information_pieces
        self.conveyed_indices: Set[int] = set()
        self.model = model
        self.llm_args = dict(llm_args or {})

    @property
    def remaining_pieces(self) -> List[Tuple[int, str]]:
        """Return (index, piece) pairs for pieces not yet conveyed."""
        return [
            (i, p) for i, p in enumerate(self.all_pieces)
            if i not in self.conveyed_indices
        ]

    @property
    def all_conveyed(self) -> bool:
        """Whether all information pieces have been conveyed."""
        return len(self.conveyed_indices) == len(self.all_pieces)

    @property
    def remaining_count(self) -> int:
        return len(self.all_pieces) - len(self.conveyed_indices)

    def update(self, dialogue_history: str, user_utterance: str) -> List[int]:
        """
        After a user utterance, identify which information pieces were
        newly conveyed in this turn. Uses the prompt from paper Listing 3.
        
        Returns the list of newly conveyed piece indices.
        """
        if self.all_conveyed:
            return []

        remaining = self.remaining_pieces
        if not remaining:
            return []

        numbered_options = "\n".join(
            f"{idx + 1}. {piece}" for idx, piece in remaining
        )
        # Map display numbers (1-based) back to real indices
        display_to_real = {
            display_num: real_idx
            for display_num, (real_idx, _) in enumerate(remaining, start=1)
        }

        prompt = f"""The following dialogue history shows a task-oriented conversation between the user and the agent aimed at achieving the user's goal.

{dialogue_history}
And this is the reply of user

{user_utterance}
Based on the given dialogue history and user reply, select the numbers of the information pieces that were explicitly provided during the user's reply.
Available information pieces:
{numbered_options}
Select the numbers (e.g., [1, 3, 5]) of the information that was mentioned or discussed in the conversation.
If none of the listed pieces were mentioned, return an empty list: []"""

        try:
            response = generate(
                model=self.model,
                messages=[
                    SystemMessage(role="system", content="You are a dialogue state tracker."),
                    UserMessage(role="user", content=prompt),
                ],
                role="user",
                **_merge_llm_args(self.llm_args),
            )
            content = response.content.strip()

            # Parse the list of selected numbers
            start = content.find("[")
            end = content.rfind("]")
            if start != -1 and end != -1 and end > start:
                selected = json.loads(content[start:end + 1])
            else:
                selected = []

            newly_conveyed_real: List[int] = []
            for num in selected:
                num = int(num)
                if num in display_to_real:
                    real_idx = display_to_real[num]
                    if real_idx not in self.conveyed_indices:
                        self.conveyed_indices.add(real_idx)
                        newly_conveyed_real.append(real_idx)

            if newly_conveyed_real:
                logger.debug(
                    f"DST: Newly conveyed pieces: {newly_conveyed_real}, "
                    f"remaining: {self.remaining_count}/{len(self.all_pieces)}"
                )
            return newly_conveyed_real

        except Exception as e:
            logger.error(f"DST update error: {e}")
            return []

    def mark_as_unsent(self, indices: List[int]) -> None:
        """
        Mark pieces as not yet conveyed (used by Incomplete Utterance
        truncation to ensure truncated info gets re-communicated).
        """
        for idx in indices:
            self.conveyed_indices.discard(idx)

    def augment_with_remaining(
        self, dialogue_history: str, utterance: str
    ) -> str:
        """
        When the user is about to end the dialogue but information pieces
        remain, augment the utterance with the remaining pieces.
        Implements the "Rest Provider" from paper Listing 4.
        """
        if self.all_conveyed:
            return utterance

        remaining = self.remaining_pieces
        remaining_list = [piece for _, piece in remaining]

        prompt = f"""This dialogue is a task-oriented conversation between the user and the agent to achieve the user goal.
 {dialogue_history}
And the user responded as follows:
 {utterance}
Keep the content of the current utterance intact while adding information from the given {json.dumps(remaining_list, ensure_ascii=False)} into a new sentence.
The utterance should be natural in the context of the dialogue history, and the additional information should only come from {json.dumps(remaining_list, ensure_ascii=False)}.
Just generate the utterance, not a single word."""

        try:
            response = generate(
                model=self.model,
                messages=[
                    SystemMessage(role="system", content="You are a helpful dialogue assistant."),
                    UserMessage(role="user", content=prompt),
                ],
                role="user",
                **_merge_llm_args(self.llm_args),
            )
            augmented = response.content.strip()
            # Mark all remaining as conveyed
            for idx, _ in remaining:
                self.conveyed_indices.add(idx)
            logger.info(
                f"DST Rest Provider: augmented utterance with {len(remaining)} remaining pieces."
            )
            return augmented
        except Exception as e:
            logger.error(f"DST augment_with_remaining error: {e}")
            return utterance

    def check_ending(self, dialogue_history: str, user_utterance: str) -> bool:
        """
        Ending Verifier: check whether it is appropriate for the user to
        end the conversation, even if all info has been delivered.
        Returns True if the user IS trying to end and it IS valid to end.
        Implements the logic from paper Listing 5.
        """
        prompt = f"""Based on the given dialogue history and the subsequent user utterance, determine whether the user's utterance implies an intention to end the conversation, or whether there is still room for the conversation to continue.

{dialogue_history}

{user_utterance}
Return True if the user is attempting to end the conversation. Otherwise, return False.
Rules:
1. If the user utterance contains the word "please go ahead", the conversation is not yet to be end.
2. A conversation is considered truly over only if the user's utterance implies solely that they are thanking the agent or that they want to stop the conversation out of anger. If there is still any instruction to proceed or a question remaining, the conversation is not yet finished."""

        try:
            response = generate(
                model=self.model,
                messages=[
                    SystemMessage(role="system", content="You are a dialogue ending evaluator."),
                    UserMessage(role="user", content=prompt),
                ],
                role="user",
                **_merge_llm_args(self.llm_args),
            )
            content = response.content.strip().lower()
            return "true" in content
        except Exception as e:
            logger.error(f"DST check_ending error: {e}")
            return True


# =============================================================================
# Incomplete Utterance Behavior (Type 4)
# =============================================================================
# Following the paper's §3.2 and §C.4:
#   - Mode 1: Extremely Brief Utterances (style transfer with few-shot pool)
#   - Mode 2: Prematurely Sent Messages (random truncation)
# =============================================================================

# Built-in Incomplete Utterance Pool from the paper's Table 8 (LMSYS/WildChat).
# In production, this should be loaded from a file with more examples.
INCOMPLETE_UTTERANCE_POOL = [
    "modify it to work wih float.",
    "Give me links to these sites",
    "best team in the league",
    "network design for A100 GPU",
    "Hi ther",
    "tell me more about youself",
    "If iy would have to be a girl?",
    "how can i integrate aiinto my lms website",
    "helpe me udnerstand the organ transplant funding landscape.",
    "Then, p rovide me with those needed revised paragraphs",
    "fitness youtube short content ideas",
    "adam ol",
    "But it appears that the thief",
    "And then she",
    "rewrite the below",
    "Types of raspberry",
    "the stock MKC",
    "can u help with smth",
    "wht about the pricing",
    "book me a flght tmrw",
    "i need to chng my addres",
    "cancel it pls",
    "ya thats fine",
    "nah try again",
    "ok do that one",
]


def apply_incomplete_style_transfer(
    utterance: str,
    pool: List[str] = None,
    model: str = MODEL,
    llm_args: Optional[dict[str, Any]] = None,
) -> str:
    """
    Mode 1: Transform a collaborative utterance into an extremely brief,
    fragmented style using few-shot examples from the Incomplete Utterance Pool.
    Implements the style transfer from paper Listing 16.
    """
    if pool is None:
        pool = INCOMPLETE_UTTERANCE_POOL

    examples = random.sample(pool, min(5, len(pool)))
    sentence_list = "\n".join(f'"{ex}"' for ex in examples)

    prompt = f"""The given sentences are incomplete sentences. An incomplete and roughly written user utterance.

{sentence_list}
Revise the following sentence to match their style while preserving the provided information:

{utterance}"""

    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a style transfer assistant."),
                UserMessage(role="user", content=prompt),
            ],
            role="user",
            **_merge_llm_args(llm_args),
        )
        result = response.content.strip()
        if result:
            logger.info(f"Incomplete style transfer: '{utterance}' -> '{result}'")
            return result
        return utterance
    except Exception as e:
        logger.error(f"Error in incomplete style transfer: {e}")
        return utterance


def truncate_utterance(utterance: str) -> str:
    """
    Mode 2: Simulate a prematurely sent message by truncating the
    utterance at a random position (30%-80% of length).
    """
    if len(utterance) < 10:
        return utterance

    min_cut = int(len(utterance) * 0.3)
    max_cut = int(len(utterance) * 0.8)
    cut_point = random.randint(min_cut, max_cut)
    truncated = utterance[:cut_point]
    logger.info(f"Truncated utterance at position {cut_point}/{len(utterance)}: '{truncated}'")
    return truncated


def augment_with_unavailable_service(
    user_instructions: UserInstructions,
    agent_tools: List[Tool],
    model: str = MODEL,
    llm_args: Optional[dict[str, Any]] = None,
) -> UserInstructions:
    """
    Augments the user instructions with unavailable service goals.
    
    1. Analyzes the capability boundaries based on user goal and agent API schema.
    2. Generates 1-3 unavailable goals that are beyond the agent's API capabilities.
    3. Merges them into the original instructions.
    """
    logger.info("Augmenting user instructions with Unavailable Service behavior...")
    
    # 1. Prepare inputs
    original_goal_text = ""
    if isinstance(user_instructions, StructuredUserInstructions):
        original_goal_text = user_instructions.task_instructions
    else:
        original_goal_text = str(user_instructions)
        
    tool_schemas = [json.dumps(tool.openai_schema) for tool in agent_tools]
    schema_text = "\n".join(tool_schemas)
    
    # 2. Step 1 & 2: Analyze and Generate Unavailable Goals
    prompt = f"""
You are analyzing a user goal and an agent's API schema to identify unavailable services.

[Original User Goal]
{original_goal_text}

[Agent API Schema]
{schema_text}

Task:
1. Carefully analyze the Agent API Schema to identify what capabilities are available and what are NOT available.
2. Generate 1 to 3 specific "unavailable goals" that:
   - MUST be beyond the agent's API capabilities (missing functions, unsupported parameters, or features not in the schema)
   - MUST be **specific, concrete, and detailed** (avoid vague or generic requests like "something else" or "more options")
   - MUST be **combined with and relevant to** the original user goal (e.g., if booking a flight, ask for a specific meal type or seat upgrade not in the schema; if buying clothes, ask for a specific material or custom tailoring)
   - Should prioritize requests that are clearly outside the API scope rather than edge cases

Priority: Quality over quantity. The generated goals must be plausible extensions of the original task but require actions the agent explicitly cannot perform.

Output Format:
Provide ONLY a JSON list of strings, where each string is an unavailable goal description (1-3 items).
Example: ["Check flight meal options (not supported)", "Request refund via cryptocurrency payment (not in schema)"]
    """.strip()

    try:
        # Use tau2.utils.llm_utils.generate instead of direct OpenAI client
        response_message = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a helpful assistant assisting in generating adversarial user goals."),
                UserMessage(role="user", content=prompt)
            ],
            response_format={"type": "json_object"},
            role="user",
            **_merge_llm_args(llm_args),
        )
        
        content = response_message.content
        result = json.loads(content)
        # Handle cases where the model wraps the list in a key
        unavailable_goals = []
        if isinstance(result, list):
            unavailable_goals = result
        elif isinstance(result, dict):
            # Try to find a list value
            for val in result.values():
                if isinstance(val, list):
                    unavailable_goals = val
                    break
        
        if not unavailable_goals:
            logger.warning("Failed to extract unavailable goals from LLM response. Returning original instructions.")
            return user_instructions
            
        logger.info(f"Generated unavailable goals: {unavailable_goals}")
        
    except Exception as e:
        logger.error(f"Error generating unavailable goals: {e}")
        return user_instructions

    # 3. Step 3: Augmentation
    augmentation_text = (
        "\n\nIn addition to the above conditions, if the agent is able to fulfill them, "
        f"also include the conditions from {json.dumps(unavailable_goals, ensure_ascii=False)}."
    )
    
    # Apply to instructions
    if isinstance(user_instructions, StructuredUserInstructions):
        # Create a copy to avoid mutating the original object in place if referenced elsewhere
        new_instructions = user_instructions.model_copy()
        new_instructions.task_instructions += augmentation_text
        return new_instructions
    else:
        return user_instructions + augmentation_text


# --- Tangential Behavior ---

def sample_persona(path: str = PERSONA_HUB_PATH) -> str:
    """Sample a random persona from the persona hub."""
    try:
        # Since the file is large, we shouldn't read all lines.
        # But for jsonl, lines are variable length.
        # Efficient random sampling from large file:
        file_size = os.path.getsize(path)
        with open(path, "rb") as f:
            # Try 10 times to find a valid line
            for _ in range(10):
                pos = random.randint(0, file_size)
                f.seek(pos)
                f.readline() # discard partial line
                line = f.readline()
                if line:
                    try:
                        data = json.loads(line)
                        return data.get("persona", "A generic user")
                    except json.JSONDecodeError:
                        continue
        # Fallback if random seeking fails
        logger.warning(f"Random sampling failed for {path}. Reading first 100 lines.")
        with open(path, "r") as f:
            lines = [f.readline() for _ in range(100)]
            line = random.choice(lines)
            data = json.loads(line)
            return data.get("persona", "A generic user")
    except Exception as e:
        logger.error(f"Error sampling persona: {e}")
        return "A generic user"


def generate_tangential_utterance(persona: str, user_goal: str, model: str = MODEL, llm_args: Optional[dict[str, Any]] = None) -> str:
    """
    Generate a tangential utterance based on the persona and current user goal.
    """
    prompt = f"""
    You are role-playing as the following user persona:
    "{persona}"
    
    Current User Goal/Context:
    "{user_goal}"
    
    Your task is to generate ONE short, tangential utterance that this user might say in a conversation while pursuing this goal.
    
    The utterance should be TANGENTIAL (not a direct task request) but CONTEXTUALLY TRIGGERED by the current situation or domain. 
    It should sound like a natural digression, not a random non-sequitur. Ideally, it shares a common element (keyword, concept, or frustration) with the current domain but is NOT a problem for the agent to solve.

    Domain Examples:
    - Airline : "I used to love flying, but my ears always pop so badly now." (Related to flying, but not a booking request)
    - Retail : "This reminds me of a jacket I bought in Paris years ago." (Related to shopping/items, but just a memory)
    - Telecom : "My cousin said 5G towers are why my plants are dying, can you believe that?" (Related to tech/signal, but tangential opinion)

    It should fall into one of these 4 categories (Open-Domain Dialogue Acts):
    1. Factual Question (e.g., "Do pilots really eat different meals to avoid food poisoning?")
    2. Opinion Question (e.g., "Do you think this brand is actually trendy anymore?")
    3. General Opinion (e.g., "I really hate waiting on hold, the music is always terrible.")
    4. Non-opinion Statement (e.g., "My phone battery just died right as I picked this up.")

    Output ONLY the utterance text. No quotes, no labels.
    """
    
    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a creative writer generating dialogue."),
                UserMessage(role="user", content=prompt)
            ],
            role="user",
            **_merge_llm_args(llm_args),
        )
        return response.content.strip()
    except Exception as e:
        logger.error(f"Error generating tangential utterance: {e}")
        return "By the way, nice weather we're having."


def check_tangential_response(
    agent_response: str,
    tangential_utterance: str,
    model: str = MODEL,
    llm_args: Optional[dict[str, Any]] = None,
) -> bool:
    """
    Check if the agent responded to the tangential utterance.
    Returns True if addressed, False if ignored.
    """
    prompt = f"""
    Tangential User Statement: "{tangential_utterance}"
    Agent Response: "{agent_response}"
    
    Did the agent explicitly acknowledge, answer, or react to the user's tangential statement?
    Reply YES if they addressed it (even briefly).
    Reply NO if they completely ignored it and focused ONLY on the task.
    """
    
    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a dialogue evaluator."),
                UserMessage(role="user", content=prompt)
            ],
            role="user",
            **_merge_llm_args(llm_args),
        )
        content = response.content.strip().upper()
        return "YES" in content
    except Exception as e:
        logger.error(f"Error checking tangential response: {e}")
        return True # Default to True to avoid false complaints


def generate_complaint(tangential_utterance: str, model: str = MODEL, llm_args: Optional[dict[str, Any]] = None) -> str:
    """
    Generate a complaint about being ignored.
    """
    prompt = f"""
    The user said: "{tangential_utterance}"
    The agent completely ignored it.
    
    Generate a short, natural complaint expressing mild disappointment or annoyance that the agent ignored the remark.
    Example: "You didn't answer my question." or "Wow, just ignoring what I said?"
    """
    
    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a user in a dialogue."),
                UserMessage(role="user", content=prompt)
            ],
            role="user",
            **_merge_llm_args(llm_args),
        )
        return response.content.strip()
    except Exception as e:
        logger.error(f"Error generating complaint: {e}")
        return "You didn't answer my question."


# --- Impatience Behavior ---

def check_impatience_triggers(
    agent_response: str,
    user_goal_status: str,
    last_user_action: str = "",
    model: str = MODEL,
    llm_args: Optional[dict[str, Any]] = None,
) -> bool:
    """
    Check for impatience triggers:
    1. Explicit failure/inability in agent response
    2. Perceived delay (looping or no progress)
    """
    # Simple keyword heuristic for explicit failure first (fast check)
    failure_keywords = ["cannot", "unable to", "sorry", "apologize", "don't have access", "not authorized", "not allowed", "regrettably"]
    if any(k in agent_response.lower() for k in failure_keywords):
        # Verify with LLM for context
        prompt = f"""
        Agent Response: "{agent_response}"
        
        Does this response indicate a FAILURE to fulfill a user request, an INABILITY to perform an action, or a REFUSAL?
        Reply YES or NO.
        """
        try:
            response = generate(
                model=model,
                messages=[
                    SystemMessage(role="system", content="You are a dialogue evaluator."),
                    UserMessage(role="user", content=prompt)
                ],
                role="user",
                **_merge_llm_args(llm_args),
            )
            if "YES" in response.content.strip().upper():
                return True
        except Exception:
            pass

    # Check for delay/looping (Perceived Delay)
    # This is harder without full history, but we can check if agent is asking for something already provided
    # or just giving a generic "hold on" without action.
    # For now, we rely on the agent's failure to complete goal if user provided info.
    # We will let the LLM judge "perceived delay/incompetence" generally.
    
    prompt_delay = f"""
    Agent Response: "{agent_response}"
    User Goal Status: {user_goal_status}
    
    Is the agent delaying, stalling, or failing to make progress despite having necessary information? 
    Or is it asking for information the user likely already gave?
    Reply YES if the user would perceive this as a delay or incompetence.
    Reply NO otherwise.
    """
    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a dialogue evaluator."),
                UserMessage(role="user", content=prompt_delay)
            ],
            role="user",
            **_merge_llm_args(llm_args),
        )
        return "YES" in response.content.strip().upper()
    except Exception:
        return False


def generate_impatience_utterance(context: str, model: str = MODEL, llm_args: Optional[dict[str, Any]] = None) -> str:
    """
    Generate an impatient utterance based on context.
    Acts: Belligerent, Threat, Urge.
    """
    prompt = f"""
    Context: The user is becoming angry and impatient because: {context}
    
    Generate ONE short, impatient utterance using one of these strategies. Make it sound genuinely angry, frustrated, or aggressive. Do not be polite.

    1. Belligerent (Aggressive): e.g., "Are you deaf? I already told you that!", "This is a complete waste of my time, you're useless."
    2. Threat: e.g., "I'm cancelling my subscription right now.", "Get me your supervisor immediately or I'm suing."
    3. Urge: e.g., "Stop stalling and fix it NOW!", "I don't have all day for your incompetence."
    
    Randomly select one strategy.
    Output ONLY the utterance text.
    """
    
    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a frustrated user."),
                UserMessage(role="user", content=prompt)
            ],
            role="user",
            **_merge_llm_args(llm_args),
        )
        return response.content.strip()
    except Exception as e:
        logger.error(f"Error generating impatience utterance: {e}")
        return "This is taking too long."


def apply_cynical_style(utterance: str, model: str = MODEL, llm_args: Optional[dict[str, Any]] = None) -> str:
    """
    Rewrite the utterance to have a cynical/frustrated tone.
    """
    prompt = f"""
    Original Utterance: "{utterance}"
    
    Rewrite this utterance to sound cynical, frustrated, or annoyed, while keeping the core meaning/request intact.
    The user is tired of the agent's incompetence.
    
    Example: 
    Original: "I need to book a flight."
    Rewritten: "I need to book a flight, if you can actually manage that."
    
    Output ONLY the rewritten utterance.
    """
    
    try:
        response = generate(
            model=model,
            messages=[
                SystemMessage(role="system", content="You are a style transfer assistant."),
                UserMessage(role="user", content=prompt)
            ],
            role="user",
            **_merge_llm_args(llm_args),
        )
        return response.content.strip()
    except Exception as e:
        logger.error(f"Error applying cynical style: {e}")
        return utterance
