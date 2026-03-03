import json
import os
import random
from typing import List, Union, Optional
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
MODEL = os.getenv("MODEL", "gpt-4.1")

# Persona Hub Path - using relative path from project root
PERSONA_HUB_PATH = os.path.join(os.getcwd(), "persona-hub", "data", "persona.jsonl")


def augment_with_unavailable_service(
    user_instructions: UserInstructions,
    agent_tools: List[Tool],
    model: str = MODEL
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


def generate_tangential_utterance(persona: str, user_goal: str, model: str = "gpt-4o-mini") -> str:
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
            ]
        )
        return response.content.strip()
    except Exception as e:
        logger.error(f"Error generating tangential utterance: {e}")
        return "By the way, nice weather we're having."


def check_tangential_response(
    agent_response: str, 
    tangential_utterance: str, 
    model: str = "gpt-4.1"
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
            ]
        )
        content = response.content.strip().upper()
        return "YES" in content
    except Exception as e:
        logger.error(f"Error checking tangential response: {e}")
        return True # Default to True to avoid false complaints


def generate_complaint(tangential_utterance: str, model: str = "gpt-4.1") -> str:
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
            ]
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
    model: str = "gpt-4.1"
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
                ]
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
            ]
        )
        return "YES" in response.content.strip().upper()
    except Exception:
        return False


def generate_impatience_utterance(context: str, model: str = "gpt-4.1") -> str:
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
            ]
        )
        return response.content.strip()
    except Exception as e:
        logger.error(f"Error generating impatience utterance: {e}")
        return "This is taking too long."


def apply_cynical_style(utterance: str, model: str = "gpt-4.1") -> str:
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
            ]
        )
        return response.content.strip()
    except Exception as e:
        logger.error(f"Error applying cynical style: {e}")
        return utterance
