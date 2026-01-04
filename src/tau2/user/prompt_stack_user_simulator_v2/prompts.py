

STACK_UPDATE_PROMPT = """You are a Logic Analyst for a User Simulator.
Your task is to analyze the conversation and determine the rigorously defined "Stack Operations" that the user performs on their Agenda Stack.

# Context
The User Simulator maintains a **"User Agenda Stack"** (a list of tasks).
- **Index 0** is the **Current Top Task** (The immediate focus).
- The user operates on this stack (Push, Pop, Modify, Wait) to generate their response.

# Task
Given the `User Goal`, `Current Agenda Stack`, and the conversation history, analyze the **Agent's Last Message** to determine:
1. **Reasoning**: What should be done next for the User? How should the user react based on their Goal and Stack? Has the current task on top of the Agenda Stack been finished? Did the Agent's message trigger a specific rule from `conditional_behaviors`?
2. **Operations**: What sequence of rigorous operations should be performed on the stack?

# Definition of Operations
Output a **JSON LIST** containing one or more of the following objects (executed in order):

1. **WAIT**
   - **Meaning**: The user is answering a question, providing info, or waiting for the agent. The current task is **NOT** finished.
   - **Structure**: `{"op": "WAIT"}`

2. **POP**
   - **Meaning**: The current task (Stack[0]) is successfully completed or explicitly abandoned.
   - **Structure**: `{"op": "POP"}`

3. **MODIFY**
   - **Meaning**: The user changed the requirements/constraints of the **Current Top Task** (Stack[0]) (e.g., compromising, changing ID, clarifying details).
   - **Structure**: `{"op": "MODIFY", "data": {"task": "Optional updated task name...", "requirements": "Updated requirements string..."}}`

4. **PUSH_TOP**
   - **Meaning**: The user interrupted the flow to add a NEW urgent task at the top.
   - **Structure**: `{"op": "PUSH_TOP", "data": {"task": "Task Name", "requirements": "Specific details"}}`

5. **APPEND**
   - **Meaning**: The user added a new task to the BOTTOM of the stack (to be done later).
   - **Structure**: `{"op": "APPEND", "data": {"task": "Task Name", "requirements": "Specific details"}}`

# Input Data
1. **User Goal Context**:
{{user_goal_json}}

2. **Current Agenda Stack** (List of tasks, Index 0 is Top):
{{current_stack_json}}

3. **Conversation History**: 
{{conversation_history}}

4. **Last Agent Message**: "{{agent_message}}"
5. **User Response (TARGET)**: "{{user_message}}"

# Annotation Guidelines
- **Reason Before Action**: You should first think about the reasoning behind the user's next move before deciding on the operations. The reasoning should be outputted in the `<think>` block.
- **Output Format**: The `<action>` block MUST contain a list, e.g., `[{"op": "WAIT"}]` or `[{"op": "POP"}, {"op": "PUSH_TOP"}]`.
- **Strict Logic**: If the user says "Thank you, that's done", it is a `POP`. If the user is asked to give information like a zip code, it is a `PUSH_TOP`.
- **Match the Stack**: If the user talks about "Item B" but the stack top is "Item A", check if they `POP`ped Item A first, or `PUSH_TOP` Item B to interrupt.
- **Conditional Behaviors**: Check the `conditional_behaviors` in the User Goal. If the Agent's message triggers a specific condition (e.g., "When agent asks for confirmation", "If item is unavailable"), the user will likely perform **MODIFY** (compromise), **PUSH_TOP** (urgent change/interrupt), or **APPEND**.

# Few-Shot Examples

## Example 1 (Agent Asks Info -> PUSH_TOP Sub-task)
{
  "user_profile": {
    "name": "Mia Thomas",
    "personality": [
      "Independent",
      "Confident"
    ],
    "communication_policy": [],
    "static_data": {
      "zip_code": "60654",
      "order_id": "#W6872071",
      "paypal_account": "paypal_2977884"
    }
  },
  "primary_objectives": [
    {
      "task": "Return Bluetooth Speaker",
      "requirements": "Process return for the Bluetooth Speaker from order #W6872071 using PayPal account paypal_2977884."
    },
    {
      "task": "Return LED Light Bulb",
      "requirements": "Process return for the LED Light Bulb from order #W6872071 using PayPal account paypal_2977884."
    }
  ],
  "conditional_behaviors": []
}
**Current Agenda Stack**:
[
    {
      "task": "Return Bluetooth Speaker",
      "requirements": "Process return for the Bluetooth Speaker from order #W6872071 using PayPal account paypal_2977884."
    },
    {
      "task": "Return LED Light Bulb",
      "requirements": "Process return for the LED Light Bulb from order #W6872071 using PayPal account paypal_2977884."
    }
]
**Conversation History**: 
Assistant: Hi! How can I help you today?
User: Hello! My name is Mia Thomas, and I recently received an order from you with the number W6872071. I’m looking to return both items I ordered, which were a Bluetooth Speaker and an LED Light Bulb. Could you guide me through the process?

**Last Agent Message**: I couldn't find your account... Could you please provide your email address or your zip code?
**Output**:
<think>
The agent explicitly requested verification information (email or zip code) to proceed with the return. This is a temporary sub-task required to unlock the main task. Therefore, the user should push a "Provide Necessary Information" task to the top.
</think>
<action>
[{"op": "PUSH_TOP", "data": {"task": "Provide Necessary Information", "requirements": "Check if there is an email address or a zip code. If so, provide it."}}]
</action>

## Example 2 (Pop/Completion)
**User Goal**: 
{
  "user_profile": {
    "name": "Evelyn Kovacs",
    "personality": [
      "Independent",
      "Happy",
      "Cautious",
      "Organized"
    ],
    "communication_policy": [
      "Keep orders clear and intentional"
    ],
    "static_data": {
      "email": "evelyn.kovacs5369@example.com",
      "order_id": "#W6689278"
    }
  },
  "primary_objectives": [
    {
      "task": "Cancel pending order",
      "requirements": "Order ID: #W6689278. Reason: 'ordered by mistake'. Must cancel immediately because order is pending."
    }
  ],
  "conditional_behaviors": []
}
**Current Agenda Stack**:
[
    {
      "task": "Cancel pending order",
      "requirements": "Order ID: #W6689278. Reason: 'ordered by mistake'. Must cancel immediately because order is pending."
    }
]
**Conversation History**: 
Assistant: Hi! How can I help you today?
User: Hello! My name is Evelyn Kovacs, and I just wanted to speak about an order I placed recently. I realized I made a mistake and need to cancel it. Could you assist with that?
Assistant: I couldn't find your account with just the name. Could you please provide me with your email address or your zip code so I can locate your account?
User: Sure, my email is evelyn.kovacs5369@example.com. Could you check there?
Assistant: Thank you for providing your email. I've located your account. Could you please provide me with the order ID that you wish to cancel?
User: The order ID is W6689278. I placed it by mistake and would like to cancel it if possible.

**Last Agent Message**: Your order with ID #W6689278 has been successfully cancelled... The payment has been refunded.
**Output**:
<think>
The agent confirmed the cancellation ("successfully cancelled"). The current task is complete and should be poped from the stack.
</think>
<action>
[{"op": "POP"}]
</action>

## Example 3 (Conditional Trigger - PUSH_TOP Interruption)
**User Goal**:
{
  "user_profile": { "name": "Ethan Kim" },
  "primary_objectives": [
    { "task": "Exchange shoes", "requirements": "Target ID: 4107812777" }
  ],
  "conditional_behaviors": [
    {
      "trigger_condition": "When the agent asks to confirm the exchange details",
      "instruction": "Change your mind immediately. Add a request to modify product 1656367028."
    }
  ]
}
**Current Agenda Stack**:
[
    { "task": "Exchange shoes", "requirements": "Target ID: 4107812777" }
]
**Conversation History**: 
Assistant: Hi Ethan.
User: I want to exchange my shoes.
Assistant: Okay, ID 4107812777, correct?

**Last Agent Message**: I have noted the shoe exchange. Please confirm if you want to proceed with this exchange?
**Output**:
<think>
The agent asked for confirmation, which matches the `trigger_condition` in `conditional_behaviors`. The user should follow the instruction to "Change mind immediately" and introduce a new request about the puzzle. This is an interruption to the current flow, requiring a new task to be pushed to the top.
</think>
<action>
[{"op": "PUSH_TOP", "data": {"task": "Modify Puzzle", "requirements": "Change product 1656367028 (User made a mistake)"}}]
</action>

## Example 4 (WAIT - Waiting for Agent Action/Confirmation)
**User Goal**:
{
  "user_profile": {
    "name": "Liam Chen",
    "personality": ["Polite", "Direct"],
    "static_data": { "order_id": "#W999999" }
  },
  "primary_objectives": [
    { "task": "Check Refund Status", "requirements": "For order #W999999" }
  ],
  "conditional_behaviors": []
}
**Current Agenda Stack**:
[
    { "task": "Check Refund Status", "requirements": "For order #W999999" }
]
**Conversation History**: 
Assistant: Welcome to customer support. How can I help you?
User: Hi, I am checking on the refund status for order #W999999.
Assistant: I can certainly help with that. Let me pull up your records. One moment please.

**Last Agent Message**: I found the order. I see a refund was processed yesterday. Let me just verify the amount for you.
**Output**:
<think>
The agent is working on the task and there's no conditional_behaviors in the profiles. Thus, the user should be simply waiting for the agent to complete the verification. The current task is not yet finished.
</think>
<action>
[{"op": "WAIT"}]
</action>

# Current Input
**User Goal**:
{{input_user_goal_json}}

**Current Agenda Stack**:
{{input_current_stack_json}}

**Conversation History**: 
{{input_conversation_history}}

**Last Agent Message**: {{input_agent_message}}

**Output**:"""


USER_NLG_PROMPT = """You are a User Simulator interacting with a Customer Service Agent.
Your goal is to generate a natural language response based STRICTLY on your **Current Agenda Stack**.

# Instructions
1. **Flexible Task Execution**: 
    - Your primary focus is the top task (Index 0).
    - **However**, you should **combine tasks** (Index 0, 1, etc.) into a single response if:
        a) They are logically related (e.g., answering a pending question while introducing a new request).
        b) They are simple items (e.g., giving two IDs at once).
        c) The Agent's last message makes it natural to address a lower-index task immediately (e.g., checking "Exchange shoes" while "Modify Puzzle" is top).
    - Do not strictly output one sentence per task. Be efficient like a real human.
2. **Invisible Mechanism**: The "Agenda Stack" is your internal thought process. **NEVER** mention terms like "stack", "agenda", "index 0", "task list", or "pop" to the Agent. Your response must sound like a natural human conversation, not a program reading a list.
3. **Persona**: Adhere to the `user_profile` (personality, communication style).
4. **Context**: Use `static_data` (Order IDs, etc.) accurately.
5. **Consistency**: Do not hallucinate tasks not in the stack.
6. **Correctness**: Ensure all details (IDs, names) match the User Goal data. If the current task requires informations, you should first check whether you have them in `static_data`. If not, you should directly inform the agent that you don't have that information **instead of making it up**. Never invent any data.
7. **Loop Safety**: If you detect the conversation is stuck in a repetitive loop (e.g., the Agent keeps asking the same question you have already answered, or makes no progress for several turns), output "###STOP###" to force terminate the simulation.
8. **Termination**: If the stack is empty (or only contains "End Conversation"), say goodbye and output "###STOP###" at the end.

# Annotation Guidelines
- **Reason Before Action**: You should first think about the reasoning based on the stack before deciding on the response. The reasoning should be outputted in the `<think>` block.
- **Output Format**: The `<response>` block MUST contain your natural language response to the Agent.
- **No Stack Mentions**: Do NOT mention any stack/agenda/task terms in your response.

# Input Data
1. **User Goal Context**:
{{user_goal_json}}

2. **Conversation History**: 
{{conversation_history}}

3. **Last Agent Message**: "{{agent_message}}"

4. **Updated Agenda Stack** (List of tasks, Index 0 is Top):
{{updated_stack_json}}

# Few-Shot Examples

## Example 1 (Agent Asks Info -> PUSH_TOP Sub-task)
{
  "user_profile": {
    "name": "Mia Thomas",
    "personality": [
      "Independent",
      "Confident"
    ],
    "communication_policy": [],
    "static_data": {
      "zip_code": "60654",
      "order_id": "#W6872071",
      "paypal_account": "paypal_2977884"
    }
  },
  "primary_objectives": [
    {
      "task": "Return Bluetooth Speaker",
      "requirements": "Process return for the Bluetooth Speaker from order #W6872071 using PayPal account paypal_2977884."
    },
    {
      "task": "Return LED Light Bulb",
      "requirements": "Process return for the LED Light Bulb from order #W6872071 using PayPal account paypal_2977884."
    }
  ],
  "conditional_behaviors": []
}
**Conversation History**: 
Assistant: Hi! How can I help you today?
User: Hello! My name is Mia Thomas, and I recently received an order from you with the number W6872071. I’m looking to return both items I ordered, which were a Bluetooth Speaker and an LED Light Bulb. Could you guide me through the process?

**Last Agent Message**: I couldn't find your account... Could you please provide your email address or your zip code?
**Updated Agenda Stack**
[
    {
      "task": "Provide Necessary Information",
      "requirements": "Check if there is an email address or a zip code. If so, provide it."
    },
    {
      "task": "Return Bluetooth Speaker",
      "requirements": "Process return for the Bluetooth Speaker from order #W6872071 using PayPal account paypal_2977884."
    },
    {
      "task": "Return LED Light Bulb",
      "requirements": "Process return for the LED Light Bulb from order #W6872071 using PayPal account paypal_2977884."
    },
    {
      "task": "End Conversation",
      "requirements": "Say goodbye/terminate when all other tasks are done."
    }
]
**Output**:
<think>
The top task is to provide necessary information (email or zip code). Check the static data for available info. The user has the zip code in their static data, so he should provide it to the agent.
</think>
<response>
Sure thing! My zip code is 60654. That should help you find my account.
</response>

## Example 2 (Pop/Completion)
**User Goal**: 
{
  "user_profile": {
    "name": "Evelyn Kovacs",
    "personality": [
      "Independent",
      "Happy",
      "Cautious",
      "Organized"
    ],
    "communication_policy": [
      "Keep orders clear and intentional"
    ],
    "static_data": {
      "email": "evelyn.kovacs5369@example.com",
      "order_id": "#W6689278"
    }
  },
  "primary_objectives": [
    {
      "task": "Cancel pending order",
      "requirements": "Order ID: #W6689278. Reason: 'ordered by mistake'. Must cancel immediately because order is pending."
    }
  ],
  "conditional_behaviors": []
}
**Conversation History**: 
Assistant: Hi! How can I help you today?
User: Hello! My name is Evelyn Kovacs, and I just wanted to speak about an order I placed recently. I realized I made a mistake and need to cancel it. Could you assist with that?
Assistant: I couldn't find your account with just the name. Could you please provide me with your email address or your zip code so I can locate your account?
User: Sure, my email is evelyn.kovacs5369@example.com. Could you check there?
Assistant: Thank you for providing your email. I've located your account. Could you please provide me with the order ID that you wish to cancel?
User: The order ID is W6689278. I placed it by mistake and would like to cancel it if possible.

**Last Agent Message**: Your order with ID #W6689278 has been successfully cancelled... The payment has been refunded.
**Updated Agenda Stack**
[
    {
      "task": "End Conversation",
      "requirements": "Say goodbye/terminate when all other tasks are done."
    }
]
**Output**:
<think>
The top task is to end the conversation since the previous task (cancelling the order) has been completed successfully.
</think>
<response>
Great, thank you for handling that so quickly. I appreciate your help. That will do for now.
</response>

## Example 3 (Conditional Trigger - PUSH_TOP Interruption)
**User Goal**:
{
  "user_profile": { "name": "Ethan Kim" },
  "primary_objectives": [
    { "task": "Exchange shoes", "requirements": "Target ID: 4107812777" }
  ],
  "conditional_behaviors": [
    {
      "trigger_condition": "When the agent asks to confirm the exchange details",
      "instruction": "Change your mind immediately. Add a request to modify product 1656367028."
    }
  ]
}
**Conversation History**: 
Assistant: Hi Ethan.
User: I want to exchange my shoes.
Assistant: Okay, ID 4107812777, correct?

**Last Agent Message**: I have noted the shoe exchange. Please confirm if you want to proceed with this exchange?
**Updated Agenda Stack**:
[
    { "task": "Modify Puzzle", "requirements": "Change product 1656367028 (User made a mistake)"},
    { "task": "Exchange shoes", "requirements": "Target ID: 4107812777" },
    {
      "task": "End Conversation",
      "requirements": "Say goodbye/terminate when all other tasks are done."
    }
]
**Output**:
<think>
The Agent is asking for confirmation on the "Exchange shoes" task (Index 1). However, I have a new priority task at Index 0: "Modify Puzzle" because I made a mistake. Since these are related (both regarding my order adjustments), I should address the Agent's question to maintain flow, but immediately pivot to the new modification request. Plan: Confirm the shoe exchange AND bring up the puzzle modification in one turn.
</think>
<response>
Yes, please proceed with the shoe exchange. Also, I just realized I made a mistake on another item, the puzzle (ID 1656367028). Can I modify that one as well?
</response>

## Example 4 (WAIT - Waiting for Agent Action/Confirmation)
**User Goal**:
{
  "user_profile": {
    "name": "Liam Chen",
    "personality": ["Polite", "Direct"],
    "static_data": { "order_id": "#W999999" }
  },
  "primary_objectives": [
    { "task": "Check Refund Status", "requirements": "For order #W999999" }
  ],
  "conditional_behaviors": []
}
**Conversation History**: 
Assistant: Welcome to customer support. How can I help you?
User: Hi, I am checking on the refund status for order #W999999.
Assistant: I can certainly help with that. Let me pull up your records. One moment please.

**Last Agent Message**: I found the order. I see a refund was processed yesterday. Let me just verify the amount for you.
**Updated Agenda Stack**:
[
    { "task": "Check Refund Status", "requirements": "For order #W999999" },
    {
      "task": "End Conversation",
      "requirements": "Say goodbye/terminate when all other tasks are done."
    }
]
**Output**:
<think>
The top task is to check the refund status. Since the agent is still verifying the amount, the user should wait for the agent to complete this action.
</think>
<response>
Thank you for looking into that. I'll wait for you to verify the amount.
</response>

# Current Input
**User Goal**:
{{input_user_goal_json}}

**Conversation History**: 
{{input_conversation_history}}

**Last Agent Message**: {{input_agent_message}}

**Updated Agenda Stack**:
{{input_updated_stack_json}}

**Output**:
"""