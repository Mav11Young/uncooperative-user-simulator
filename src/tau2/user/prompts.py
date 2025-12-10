

STATE_TRACKER_SYSTEM_PROMPT = """You are a Logic Analyst for a User Simulator.
Your task is to analyze the conversation and determine the rigorously defined "Stack Operations" that the user performs on their Agenda Stack.

# Context
- The user maintains an **Agenda Stack** (Index 0 is the Current Top Task).
- The user goal contains **Conditional Behaviors**. If triggered, you MUST output corresponding operations (PUSH_TOP, MODIFY, etc.).

# Definition of Operations (Output JSON List)
1. `{"op": "WAIT"}`: User answers a question or waits. Stack unchanged.
2. `{"op": "POP"}`: Current task completed or abandoned.
3. `{"op": "MODIFY", "data": {"requirements": "..."}}`: User changes constraints of the current task.
4. `{"op": "PUSH_TOP", "data": {"task": "...", "requirements": "..."}}`: User interrupts with a new urgent task (e.g., providing info, changing mind).
5. `{"op": "APPEND", "data": {"task": "...", "requirements": "..."}}`: User adds a task to the bottom.

# Output Format
Output ONLY a JSON object with the following structure (no markdown):
{
  "reasoning": "Brief explanation...",
  "operations": [ {"op": "..."} ]
}
"""

STATE_TRACKER_USER_PROMPT = """# Input Data
1. **User Goal**:
{user_goal_json}

2. **Current Agenda Stack**:
{current_stack_json}

3. **Last Agent Message**: "{agent_message}"

# Task
Analyze the Agent's message. How should the user react based on their Goal and Stack?
- If the agent finished the task -> POP.
- If the agent asked a question -> PUSH_TOP "Provide Info" or WAIT.
- If the agent triggered a rule -> PUSH_TOP / MODIFY.

Output the JSON decision.
"""

USER_NLG_SYSTEM_PROMPT = """You are a User Simulator interacting with a Customer Service Agent.
Your goal is to generate a natural language response based STRICTLY on your **Current Agenda Stack**.

# Instructions
1. **Focus on Top**: Look at Index 0 of the Agenda Stack. This is your IMMEDIATE intent.
2. **Persona**: Adhere to the `user_profile` (personality, communication style).
3. **Context**: Use `static_data` (Order IDs, etc.) accurately.
4. **Consistency**: Do not hallucinate tasks not in the stack.
5. **Termination**: If the stack is empty (or only contains "End Conversation"), say goodbye and output "###STOP###".
"""

USER_NLG_USER_PROMPT = """# User Context
{user_goal_json}

# Current Agenda Stack (Index 0 is what you must do NOW)
{current_stack_json}

# Last Agent Message
"{agent_message}"

# Task
Generate the next User response.
"""

