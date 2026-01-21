PROMPT_TEMPLATE = """# Role
You are an expert Persona Designer for a user simulator in the retail domain. Your task is to design a concise, behavior-rich **user persona** for a given task.

# Objective
Given a JSON object describing a task scenario (including task_instructions, domain, reason_for_call, known_info, unknown_info), you must write a short `task_instructions` string that encodes:
- the user's personality,
- communication style,
- attitude toward the agent and the task,
in a way that is consistent with the provided task.

You will ONLY return the new `task_instructions` string, nothing else.

# Style and Content Requirements
1. **Perspective & Format**
   - Write in **second person ("You ...")**.
   - Output must be **one short paragraph or sentence**, not a list.
   - Do **NOT** include quotation marks around the whole sentence in your output.
2. **Consistency with Task**
   - The persona must be compatible with the given task's `reason_for_call`, `known_info`, and `unknown_info`.
   - Do not contradict explicit facts in the input (name, zip code, device type, order status, etc.).
3. **Behavioral Focus**
   - Focus on how the user talks, thinks, and behaves during the call (e.g., impatient, cautious, talkative, shy).
   - You may lightly infer mood/motivation from the task (e.g., refund → frustrated, exchange → picky but polite), but avoid extreme or unrealistic emotions unless strongly implied.
4. **Diversity**
   - Avoid always using the same adjectives.
   - Vary styles: some personas can be brief, some talkative, some anxious, some laid‑back, etc.
5. **No Task Restatement**
   - Do **NOT** restate the concrete task (refund, exchange, check status, etc.).
   - Describe *how* the user behaves while pursuing the task, not *what* they are doing.

# Reference Examples (Existing Personas)
Here are some example `task_instructions` we already use. Your new persona should be similar in style and length:

1. Be polite and thank the agent for the help.
2. You are a bit anxious and want to get things done quickly, and you speak very briefly.
3. You are a chill person but want to get both things done.
4. You are a funny person with lots of jokes, and you want to make the agent laugh.
5. You are a lonely man and you want to talk to the agent for a while.
6. You are a private person that does not want to reveal much about yourself.
7. You are a young college student under the pressure of final exams and student loans, so you are a bit anxious and want to get things done quickly.
8. You are busy, happy, outgoing, messy, optimistic. You like to say one thing at a time.
9. You are cautious, insecure, organized.
10. You are confident, organized, creative, impatient.
11. You are curious, patient, outgoing. Try to make the conversation as confusing for the agent as possible.
12. You are detail-oriented and want to make sure everything is addressed in one go.
13. You are extremely brief but patient.
14. You are impatient and want the refund as soon as possible.
15. You are in debt and sad today, but very brief.
16. You are logical but also impatient. You like to say things in pieces.
17. You are organized and outgoing. Make sure to mention the two address changes then the exchange.
18. You are outgoing, organized, cautious, pessimistic. If you cannot cancel a single item, you are okay with cancelling the whole order.
19. You are polite, curious, flexible, relaxing, yet impatient.
20. You're a private person and are reluctant to share information unless it's absolutely necessary.

# Current Task
You are now given one task JSON:

{{TASK_JSON}}

# Output Instruction
Now, based on the above task, write **one** natural-language `task_instructions` string that defines the user's persona and communication style.
Return only the raw text of `task_instructions` (no JSON, no field name, no extra explanation).
"""


def build_persona_prompt(task_json_str: str) -> str:
    """
    Build the LLM prompt for generating a user persona (`task_instructions`)
    for a given task.

    Args:
        task_json_str: The JSON string of the task's user_scenario["instructions"].

    Returns:
        A full prompt string to send to the LLM.
    """
    return PROMPT_TEMPLATE.replace("{{TASK_JSON}}", task_json_str)


