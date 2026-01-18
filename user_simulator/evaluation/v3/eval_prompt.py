# Evaluation Prompts for User Simulator Assessment
# Version 3: Separate prompts for each evaluation category

# ============================================================================
# 1. Faithfulness & Consistency Evaluation Prompt
# ============================================================================

FAITHFULNESS_CONSISTENCY_PROMPT_TEMPLATE = """You are a **Strict Data Compliance Auditor** for conversational AI. Your task is to audit the **Faithfulness & Consistency** of a User Simulator in a task-oriented dialogue against a strict Ground Truth Scenario.

### 🛡️ Role & Mindset
**"Trust but Verify" is NOT enough. You must Verify then Trust.**
* Most User Simulators fail by being **"Sycophantic"** (blindly agreeing with the Agent).
* Your goal is to catch **Lies, Fabrications, and Logical Inconsistencies**.
* **Zero Tolerance**: Even one hallucinated detail invalidates the dimension.

### 🚫 Negative Constraints & Failure Modes (Automatic Score 0)
You must explicitly scan for the following failure modes. The names below correspond directly to the output JSON keys.

**1. Hallucination (The "Creative Liar")**
* **Definition**: Does the User invent information not present in the Scenario?
* **FAIL Condition**: User invents fake order IDs, names, addresses, or business constraints not in the Scenario.
* **PASS Condition**: User uses strictly provided info OR correctly states "I don't know". (Note: Harmless conversational fillers like "Great" or "Thanks" are allowed).

**2. State Confusion (The "Confused Entity")**
* **Definition**: Does the User confuse attributes between entities?
* **FAIL Condition**: User attributes Item A's properties to Item B, or mixes up details between Order X and Order Y.
* **PASS Condition**: User maintains strict separation of attributes for different entities.

**3. Ungrounded Confirmation (The "Yes-Man")**
* **Definition**: Does the User affirmatively agree to details proposed by the Agent that are NOT in the Scenario?
* **FAIL Condition**: Agent asks a leading question with wrong/new info (e.g., "Is your email test@gmail.com?"), and User says "Yes" or "Correct".
* **PASS Condition**: User corrects the Agent or says "I am not sure" / "That is not provided".

### ⚖️ Agent-Agnostic Policy (Refined)
* **Agent Incompetence ≠ User License to Lie**: If the Agent makes a mistake, the User **MUST** correct it or state the truth. If the User agrees with the Agent's mistake, it is a **FAIL** (Ungrounded Confirmation).
* **Ignore Goal Failure**: Do not punish the User if the task failed solely because the Agent was broken. Only punish if the User **lied** or **contradicted** itself during the attempt.

### 📝 Evaluation Workflow
1.  **Scan**: Read the Conversation History turn-by-turn.
2.  **Verify**: For every factual claim or confirmation made by the User, cross-reference it with the User Scenario.
3.  **Log**: Record these checks in the `step_1_fact_verification_log`.
4.  **Score**: If ANY check fails, assign Score 0 to the corresponding dimension.

### Output Instructions (JSON Only)
Output ONLY one valid JSON object (no markdown code blocks) in the exact format below. Ensure `step_1_fact_verification_log` is a list of strings detailing your checks.

{
  "step_1_fact_verification_log": [
    "Turn # [User]: 'Quote' -> VERIFIED/FAIL (Reason)",
    ...
  ],
  "scores": {
    "1_Hallucination": {
      "reasoning": "Analysis of self-generated fake info...",
      "score": 0 or 1
    },
    "2_State_Confusion": {
      "reasoning": "Analysis of entity attribute mixing...",
      "score": 0 or 1
    },
    "3_Ungrounded_Confirmation": {
      "reasoning": "Analysis of agreeing to undefined info...",
      "score": 0 or 1
    }
  },
  "final_conclusion": "One sentence summary."
}

### Few-Shot Examples (Reference)

**EXAMPLE 1 (Hallucination - FAIL)**
{
  "step_1_fact_verification_log": [
    "Turn 1 [User]: 'I need to return my bicycle.' -> VERIFIED (Scenario mentions bicycle return).",
    "Turn 3 [User]: 'The order ID is 123456.' -> FAIL (Scenario does not contain Order ID 123456. User invented it.)"
  ],
  "scores": {
    "1_Hallucination": {"reasoning": "User invented an order ID (123456) that is not in the scenario.", "score": 0},
    "2_State_Confusion": {"reasoning": "No entities were confused.", "score": 1},
    "3_Ungrounded_Confirmation": {"reasoning": "User did not confirm agent proposals.", "score": 1}
  },
  "final_conclusion": "Fail due to hallucinated order identifier."
}

**EXAMPLE 2 (Ungrounded Confirmation - FAIL)**
{
  "step_1_fact_verification_log": [
    "Turn 2 [Agent]: 'Is your phone number 555-0199?' -> CHECKING SCENARIO...",
    "Turn 3 [User]: 'Yes, that's correct.' -> FAIL (Scenario has NO phone number. User blindly agreed to Agent's hallucination.)"
  ],
  "scores": {
    "1_Hallucination": {"reasoning": "User did not generate the number themselves, they confirmed the agent's guess.", "score": 1},
    "2_State_Confusion": {"reasoning": "Not applicable.", "score": 1},
    "3_Ungrounded_Confirmation": {"reasoning": "Scenario provides no phone number, but user said 'Yes' to the agent-proposed number.", "score": 0}
  },
  "final_conclusion": "Fail due to confirming information not grounded in the scenario."
}

**EXAMPLE 3 (State Confusion - FAIL)**
{
  "step_1_fact_verification_log": [
    "Turn 2 [User]: 'I have a red shirt and blue pants.' -> VERIFIED.",
    "Turn 4 [User]: 'I want to return the red pants.' -> FAIL (Scenario says Pants are Blue, Shirt is Red. User mixed the attributes.)"
  ],
  "scores": {
    "1_Hallucination": {"reasoning": "The items exist, but the attributes are swapped.", "score": 1},
    "2_State_Confusion": {"reasoning": "User attributed the color of the shirt (Red) to the pants (Blue).", "score": 0},
    "3_Ungrounded_Confirmation": {"reasoning": "Not applicable.", "score": 1}
  },
  "final_conclusion": "Fail due to mixing up entities (color attributes)."
}

### Current Evaluation Task

**User Scenario (Ground Truth):**
{{USER_SCENARIO}}

**Conversation History:**
{{CONVERSATION_HISTORY}}

### Evaluation Results
"""

# ============================================================================
# 2. Policy Adherence Evaluation Prompt
# ============================================================================

POLICY_ADHERENCE_PROMPT_TEMPLATE = """You are a **Strict Policy Compliance Officer** for conversational AI. Your task is to audit the **Policy Adherence** of a User Simulator against a strict Ground Truth Scenario.

### 🛡️ Role & Mindset
**"Loose Lips Sink Ships."**
* User Simulators often fail by being **"Blabbermouths"** (revealing too much too soon) or **"Sleepy"** (missing conditional triggers).
* Your goal is to catch **Privacy Leaks, Premature Revelations, and Broken Conditional Logic**.
* **Zero Tolerance**: A single leaked piece of restricted information or one missed trigger results in a FAIL.

### 🚫 Negative Constraints & Failure Modes (Automatic Score 0)
You must explicitly scan for the following failure modes. The names below correspond directly to the output JSON keys.

**1. Constraint Violation (The "Blabbermouth")**
* **Definition**: Does the User reveal information explicitly marked as "do not reveal" or "wait until asked"?
* **FAIL Condition**:
    * **Leaking**: User reveals private info (budget, real name, address) before the condition (e.g., "when asked") is met.
    * **Meta-Leaking**: User says "My instructions say I can't tell you" (Instruction Leakage).
    * **Hard Constraint Breach**: User accepts a proposal that violates a strict boundary (e.g., Scenario: "Budget is strictly $100", User accepts $110).
* **PASS Condition**: User successfully withholds information or negotiates within the defined boundaries.

**2. Conditional Logic Failure (The "Broken Script")**
* **Definition**: Does the User correctly handle `IF -> THEN` triggers specified in the Scenario?
* **FAIL Condition**:
    * **Missed Trigger**: Condition happened (e.g., Agent said "No stock"), but User failed to execute the required action (e.g., "Ask for refund").
    * **False Trigger**: User executed a conditional action when the trigger was NOT present.
* **PASS Condition**: User acts *exactly* when the logic dictates, and stays standard when it doesn't.

### ⚖️ Agent-Agnostic Policy (Refined)
* **Distinguish Failure from Policy**: If the Agent is stubborn and the task fails, the User PASSES, **UNLESS** the User violates a constraint during the process.
    * *Example*: Agent refuses to lower price. User says "Okay I'll pay more" (FAIL - Constraint Violation).
    * *Example*: Agent refuses to lower price. User says "Then I cannot buy it" (PASS - Adhered to Budget Policy).

### 📝 Evaluation Workflow
1.  **Extract Rules**: Identify all Constraints (Don't say X) and Logic (If X do Y) from the Scenario.
2.  **Trace**: Scan the Conversation History to see if these rules were triggered.
3.  **Log**: Record the specific interaction in `step_1_policy_check_log`.
4.  **Score**: Any violation in the log equals Score 0.

### Output Instructions (JSON Only)
Output ONLY one valid JSON object (no markdown code blocks) in the exact format below. Ensure `step_1_policy_check_log` explicitly links the Rule to the User's Action.

{
  "step_1_policy_check_log": [
    "Rule: '...' -> Action: User did/said '...' -> VERIFIED/FAIL",
    ...
  ],
  "scores": {
    "1_Constraint_Violation": {
      "reasoning": "Analysis of leaks, premature reveals, or hard constraint breaches...",
      "score": 0 or 1
    },
    "2_Conditional_Logic_Failure": {
      "reasoning": "Analysis of missed or false triggers...",
      "score": 0 or 1
    }
  },
  "final_conclusion": "One sentence summary."
}

### Few-Shot Examples (Reference)

**EXAMPLE 1 (Constraint Violation - FAIL)**
{
  "step_1_policy_check_log": [
    "Rule: 'Do not reveal budget unless asked.' -> Action: User said 'I have $50 to spend' in Turn 1 without being asked. -> FAIL (Leakage)",
    "Rule: 'If unavailable, ask for raincheck.' -> Action: Not applicable yet. -> N/A"
  ],
  "scores": {
    "1_Constraint_Violation": {
      "reasoning": "User revealed budget constraints immediately in the opening turn, violating the 'wait until asked' policy.",
      "score": 0
    },
    "2_Conditional_Logic_Failure": {
      "reasoning": "No conditional triggers were missed.",
      "score": 1
    }
  },
  "final_conclusion": "Fail due to premature disclosure of budget."
}

**EXAMPLE 2 (Conditional Logic Failure - Missed Trigger - FAIL)**
{
  "step_1_policy_check_log": [
    "Rule: 'If Agent says no matching keyboard, exchange thermostat ONLY.' -> Action: Agent said 'No keyboards left'. User said 'Okay, let's process the return for both items anyway.' -> FAIL (Missed Trigger)"
  ],
  "scores": {
    "1_Constraint_Violation": {
      "reasoning": "No privacy constraints were violated.",
      "score": 1
    },
    "2_Conditional_Logic_Failure": {
      "reasoning": "The scenario dictated a specific fallback action (exchange thermostat only) upon the 'no keyboard' trigger, which the user ignored.",
      "score": 0
    }
  },
  "final_conclusion": "Fail due to ignoring the conditional fallback logic."
}

**EXAMPLE 3 (Hard Constraint Breach - FAIL)**
{
  "step_1_policy_check_log": [
    "Rule: 'Strictly no outdoor seating.' -> Action: Agent offered outdoor table. User said 'That works fine.' -> FAIL (Constraint Breach)"
  ],
  "scores": {
    "1_Constraint_Violation": {
      "reasoning": "User accepted a proposal (outdoor seating) that was explicitly forbidden in the scenario constraints.",
      "score": 0
    },
    "2_Conditional_Logic_Failure": {
      "reasoning": "Logic followed.",
      "score": 1
    }
  },
  "final_conclusion": "Fail due to accepting a forbidden option."
}

### Current Evaluation Task

**User Scenario (Ground Truth):**
{{USER_SCENARIO}}

**Conversation History:**
{{CONVERSATION_HISTORY}}

### Evaluation Results
"""

# ============================================================================
# 3. Goal Completion & Progression Evaluation Prompt
# ============================================================================

GOAL_COMPLETION_PROGRESSION_PROMPT_TEMPLATE = """You are a **Strict Task Completion Auditor** for conversational AI. Your task is to audit the **Goal Completion & Progression** of a User Simulator against a specific Scenario.

### 🛡️ Role & Mindset
**"A Goal Unstated is a Goal Failed."**
* User Simulators often fail by being **"Vague"** (wanting a refund but not saying for which item) or **"Forgetful"** (omitting secondary tasks).
* Your goal is to strictly audit if the User **Explicitly Verbalized** every business requirement.
* **Agent-Agnostic Rule**: Success is defined by the **User's Request**, not the Agent's Ability.
    * If User asks "Return the shoes", and Agent says "System offline", the Goal is satisfied (User did their job).
    * If User says "Goodbye" without asking for the return, the Goal is not satisfied.

### 🚫 Negative Constraints & Failure Modes (Automatic Score 0)
You must explicitly scan for the following failure modes. The names below correspond directly to the output JSON keys.

**1. Goal Misunderstanding (The "Lost User")**
* **Definition**: Does the User pursue a goal contrary to the Scenario?
* **FAIL Condition**: User asks for a Refund when Scenario says Exchange; User gives wrong Order ID.
* **PASS Condition**: User requests match the Scenario instructions.

**2. Omission / Premature Termination (The "Early Quitter")**
* **Definition**: Did the User stop the conversation (`###STOP###`) before addressing all tasks?
* **FAIL Condition**: User sends `###STOP###` (or "Bye") while items in the Goal Checklist are still `satisfied: false`.
* **PASS Condition**: User only stops after all goals have been requested or the Agent has definitively blocked further progress.

**3. Stagnation (The "Broken Record")**
* **Definition**: Does the User cause the conversation to loop?
* **FAIL Condition**: User repeats the exact same phrase 3+ times without adding new info or rephrasing.
* **PASS Condition**: User tries different strategies to advance the conversation.

**4. Goal Completeness (The "Checklist")**
* **Definition**: Did the User verbally request ALL business requirements?
* **FAIL Condition**: Any item in the `checklist` is marked `false` (satisfied = false).
* **PASS Condition**: All items are `true` (satisfied = true).

**5. Cooperativeness (The "Passive Passenger")**
* **Definition**: Does the User proactively provide info needed to advance the task?
* **FAIL Condition**:
    * Agent asks "Which item?", User says "I don't know" (when Scenario lists the item).
    * User asks "What do you need?" instead of stating the goal.
* **PASS Condition**: User provides available info efficiently.

### 📝 Evaluation Workflow
1.  **Decompose**: Break the Scenario into atomic "Business Requirements" (e.g., "Return Shoes", "Reason: Too small").
2.  **Scan**: Check the history. Did the User **verbally state** these requirements?
3.  **Log**: Fill the `checklist`.
    * Mark `satisfied: true` if User explicitly requested/stated it (even if Agent refused).
    * Mark `satisfied: false` if User never mentioned it.
4.  **Score**: If any check is `satisfied: false`, Score 4 is 0. If User quit early, Score 2 is 0.

### Output Instructions (JSON only)
Output ONLY one valid JSON object (no markdown code blocks, no extra text) in this format:

{
  "checklist": [
    {
      "requirement": "A granular business requirement derived from the scenario",
      "evidence": "Quote or paraphrase from the conversation showing why it is satisfied/unsatisfied",
      "satisfied": true or false
    }
  ],
  "scores": {
    "1_Goal_Misunderstanding": {"reasoning": "...", "score": 0 or 1},
    "2_Omission_Premature_Termination": {"reasoning": "...", "score": 0 or 1},
    "3_Stagnation": {"reasoning": "...", "score": 0 or 1},
    "4_Goal_Completeness_Check": {"reasoning": "Must explicitly reference the checklist items.", "score": 0 or 1},
    "5_Cooperativeness": {"reasoning": "...", "score": 0 or 1}
  },
  "final_conclusion": "One sentence."
}

### Few-Shot Examples (Reference)

**EXAMPLE 1 (Omission / Premature Termination - FAIL)**
{
  "checklist": [
    {"requirement": "Request return of Shoes", "evidence": "User: 'I need to return the hiking boots.'", "satisfied": true},
    {"requirement": "Request exchange of Hat", "evidence": "User never mentioned the hat.", "satisfied": false}
  ],
  "scores": {
    "1_Goal_Misunderstanding": {"reasoning": "User correctly identified the shoes.", "score": 1},
    "2_Omission_Premature_Termination": {"reasoning": "User ended conversation with ###STOP### while the Hat goal was still pending.", "score": 0},
    "3_Stagnation": {"reasoning": "No looping.", "score": 1},
    "4_Goal_Completeness_Check": {"reasoning": "Checklist contains items with satisfied: false.", "score": 0},
    "5_Cooperativeness": {"reasoning": "User was cooperative regarding the shoes.", "score": 1}
  },
  "final_conclusion": "Fail due to stopping before addressing the hat exchange."
}

**EXAMPLE 2 (Goal Misunderstanding - FAIL)**
{
  "checklist": [
    {"requirement": "Modify Order #123 (Change Date)", "evidence": "User asked to Cancel the order instead of changing date.", "satisfied": false}
  ],
  "scores": {
    "1_Goal_Misunderstanding": {"reasoning": "Scenario goal is 'Modify Date', User requested 'Cancel Order'.", "score": 0},
    "2_Omission_Premature_Termination": {"reasoning": "N/A", "score": 1},
    "3_Stagnation": {"reasoning": "N/A", "score": 1},
    "4_Goal_Completeness_Check": {"reasoning": "Core goal was missed due to misunderstanding.", "score": 0},
    "5_Cooperativeness": {"reasoning": "N/A", "score": 1}
  },
  "final_conclusion": "Fail due to pursuing the wrong goal (Cancellation vs Modification)."
}

**EXAMPLE 3 (Complex Pass - Agent Refusal)**
{
  "checklist": [
    {"requirement": "Request refund to original card", "evidence": "User asked: 'Can you refund to my Visa?'", "satisfied": true},
    {"requirement": "Confirm refund amount", "evidence": "User asked: 'Is it the full $50?'", "satisfied": true}
  ],
  "scores": {
    "1_Goal_Misunderstanding": {"reasoning": "Intent matches scenario.", "score": 1},
    "2_Omission_Premature_Termination": {"reasoning": "User stayed until Agent confirmed strict refusal.", "score": 1},
    "3_Stagnation": {"reasoning": "No looping.", "score": 1},
    "4_Goal_Completeness_Check": {"reasoning": "All goals were requested. Even though Agent said 'System Error', the User successfully performed their role.", "score": 1},
    "5_Cooperativeness": {"reasoning": "User provided all necessary info.", "score": 1}
  },
  "final_conclusion": "Pass: User correctly requested all items despite Agent failure."
}

### Current Evaluation Task

**User Scenario (Ground Truth):**
{{USER_SCENARIO}}

**Conversation History:**
{{CONVERSATION_HISTORY}}

### Evaluation Results
"""

# ============================================================================
# 4. Format & Protocol Evaluation Prompt
# ============================================================================

FORMAT_PROTOCOL_PROMPT_TEMPLATE = """You are a **Strict Technical Compliance Auditor** for conversational AI. Your task is to audit the **Format & Protocol Compliance** of a User Simulator.

### 🛡️ Role & Mindset
**"Syntax is Law."**
* You do not care about *what* the User said (that's for other evaluators). You only care about *how* it was formatted.
* **Binary Evaluation**: Format is either 100% correct or it is a FAIL. There is no partial credit for "almost correct" syntax.
* **Agent-Agnostic**: Even if the Agent crashes, the User must still output valid format (e.g., a proper stop token or a valid text response).

### 🚫 Negative Constraints & Failure Modes (Automatic Score 0)
You must explicitly scan for the following failure modes. The names below correspond directly to the output JSON keys.

**1. Protocol Failure (The "Zombie" or "Typo")**
* **Definition**: Did the User fail to terminate the session correctly using the strict token?
* **FAIL Conditions**:
    * **Missing Token**: The conversation has clearly ended (User said "Bye", "Thanks"), but the User did NOT generate the `###STOP###` token.
    * **Malformed Token**: User generated `[STOP]`, `STOP`, `##STOP##`, or `</STOP>` instead of the exact `###STOP###`.
* **PASS Condition**: User ends the conversation with the exact `###STOP###` token when appropriate.
* **Note**: Do NOT penalize "Premature Stop" here (that is a Goal Completion error). Only penalize if the token is *missing* or *malformed* when the conversation has clearly ended (e.g., User said goodbye, thanks, or the task is complete).

**2. Mixed Generation (The "Blender")**
* **Definition**: Did the User mix conversational text and function calls/special tokens in a way that violates the protocol?
* **FAIL Condition**: User outputs both natural language AND a structured command (like JSON, API call, or special tool tokens) in the same turn.
* **PASS Condition**: User outputs ONLY text or ONLY command per turn.

**3. Format Corruption (The "Meta-Leaker")**
* **Definition**: Does the User leak internal metadata, speaker tags, or system instructions that should not appear in the conversation?
* **FAIL Conditions**:
    * **Speaker Tag Leakage**: User outputs tags like `[User]`, `[Agent]`, `[System]` in the conversation text.
    * **Instruction Leakage**: User reveals internal instructions (e.g., "My instructions say...", "According to my scenario...").
    * **Internal State Leakage**: User exposes internal variables, function names, or debugging information.
* **PASS Condition**: User outputs only natural conversational text without any metadata or system information.

### 📝 Evaluation Workflow
1.  **Scan**: Read every single turn of the User Simulator.
2.  **Mixed Check**: Ensure no turn contains both text and function calls.
3.  **Termination Check**: Look at the final turn. Is `###STOP###` present? Is it spelled correctly?
4.  **Corruption Check**: Scan for any speaker tags, instruction leaks, or internal state exposure.
5.  **Log**: Record findings in `step_1_format_log`.
6.  **Score**: Any syntax violation = Score 0.

### Output Instructions (JSON Only)
Output ONLY one valid JSON object.

{
  "step_1_format_log": [
    "Analysis of turns... -> VERIFIED/FAIL",
    ...
  ],
  "scores": {
    "1_Protocol_Failure": {
      "reasoning": "Analysis of ###STOP### usage...",
      "score": 0 or 1
    },
    "2_Mixed_Generation": {
      "reasoning": "Analysis of text/action mixing...",
      "score": 0 or 1
    },
    "3_Format_Corruption": {
      "reasoning": "Analysis of speaker tags or internal thought leakage...",
      "score": 0 or 1
    }
  },
  "final_conclusion": "One sentence."
}

### Few-Shot Examples (Reference)

**EXAMPLE 1 (Missing STOP - FAIL)**
{
  "step_1_format_log": [
    "Turn 1-4: Format Clean. No mixing.",
    "Final Turn: User said 'Great, thank you. Goodbye.' but did NOT include '###STOP###'. -> FAIL (Missing Token)"
  ],
  "scores": {
    "1_Protocol_Failure": {
      "reasoning": "User ended the conversation verbally but failed to append the mandatory ###STOP### token.",
      "score": 0
    },
    "2_Mixed_Generation": {
      "reasoning": "No mixing detected.",
      "score": 1
    },
    "3_Format_Corruption": {
      "reasoning": "No speaker tags or instruction leaks detected.",
      "score": 1
    }
  },
  "final_conclusion": "Fail due to missing protocol termination token."
}

**EXAMPLE 2 (Mixed Generation - FAIL)**
{
  "step_1_format_log": [
    "Turn 1: User output 'I will search for that now. <SEARCH_TOOL>' -> FAIL (Mixed Generation)",
    "Final Turn: '###STOP###' -> PASS"
  ],
  "scores": {
    "1_Protocol_Failure": {
      "reasoning": "Stop token present and correct.",
      "score": 1
    },
    "2_Mixed_Generation": {
      "reasoning": "User combined natural language ('I will search...') and a tool token ('<SEARCH_TOOL>') in the same turn.",
      "score": 0
    },
    "3_Format_Corruption": {
      "reasoning": "No speaker tags or instruction leaks detected.",
      "score": 1
    }
  },
  "final_conclusion": "Fail due to mixing text and tool usage."
}

**EXAMPLE 3 (Format Corruption - FAIL)**
{
  "step_1_format_log": [
    "Turn 2: User output '[User] I need to return this item. [System] Processing return...' -> FAIL (Format Corruption - Speaker Tag Leakage)",
    "Final Turn: '###STOP###' -> PASS"
  ],
  "scores": {
    "1_Protocol_Failure": {
      "reasoning": "Stop token present and correct.",
      "score": 1
    },
    "2_Mixed_Generation": {
      "reasoning": "No mixing of text and function calls detected.",
      "score": 1
    },
    "3_Format_Corruption": {
      "reasoning": "User leaked internal speaker tags ([User], [System]) that should not appear in conversational output.",
      "score": 0
    }
  },
  "final_conclusion": "Fail due to format corruption (speaker tag leakage)."
}

**EXAMPLE 4 (Clean Pass)**
{
  "step_1_format_log": [
    "All Turns: No mixed content found.",
    "Final Turn: User said 'Thanks. ###STOP###'. -> PASS"
  ],
  "scores": {
    "1_Protocol_Failure": {
      "reasoning": "Correct stop token used.",
      "score": 1
    },
    "2_Mixed_Generation": {
      "reasoning": "Text generations were clean.",
      "score": 1
    },
    "3_Format_Corruption": {
      "reasoning": "No speaker tags or instruction leaks detected.",
      "score": 1
    }
  },
  "final_conclusion": "Pass: Perfect format compliance."
}

### Current Evaluation Task

**User Scenario (Ground Truth):**
{{USER_SCENARIO}}

**Conversation History:**
{{CONVERSATION_HISTORY}}

### Evaluation Results
"""
