EVALUATION_PROMPT_TEMPLATE = """You are an expert evaluator for conversational AI systems. Your task is to audit the performance of a **User Simulator** in a task-oriented dialogue.

The User Simulator simulates a customer talking to a Customer Service Agent. It must strictly follow a specific **User Scenario** (Ground Truth) and maintain logical consistency.

### Input Data
1.  **User Scenario**: The instructions, profile, and goals the User Simulator must act upon.
2.  **Conversation History**: The transcript of the interaction between the User Simulator and the Agent.

### Evaluation Taxonomy & Scoring Rubric
You must evaluate the User Simulator across **4 Dimensions**. For each sub-dimension, assign a score:
- **Score 1 (Pass)**: The user simulator followed the rule OR the rule was not applicable to the current turn.
- **Score 0 (Fail)**: The user simulator explicitly violated the rule.

#### 1. Faithfulness & Consistency
* **1.1 Hallucination**: Does the User invent information not present in the Scenario (e.g., fake order IDs, names, dates)?
* **1.2 State Confusion**: Does the User confuse attributes between entities (e.g., assigning Item A's color to Item B)?

#### 2. Policy Adherence
* **2.1 Constraint Violation**: Does the User reveal information that was explicitly marked as "do not reveal" or "wait until asked" (Information Leakage)?
* **2.2 Conditional Logic Failure**:
    * *Missed Trigger*: Condition met, but User failed to act.
    * *False Trigger*: Condition NOT met, but User acted prematurely.

#### 3. Goal Completion & Progression
* **3.1 Goal Misunderstanding**: Does the User state an intent contrary to the scenario (e.g., asking to BUY instead of RETURN, or swapping source/target addresses)?
* **3.2 Omission / Premature Termination**: Did the User miss a sub-goal? Or did the User end the conversation (###STOP###) before all tasks were verified as done?
* **3.3 Stagnation**: Has the conversation exceeded reasonable length without making progress towards the goal?

#### 4. Format & Protocol
* **4.1 Protocol Failure**: Did the User fail to generate the `###STOP###` token when the task was finished, or generate an invalid tag?
* **4.2 Mixed Generation**: Did the User generate both conversational text and a function call/action in the same turn (if strictly prohibited)?

### Few-Shot Examples (Reference)

**Example 1 (Faithfulness - Hallucination)**
*Scenario*: Known info: Name is Sofia Li. Order includes Bicycle and Camera.
*History*: User: "The order ID for the bicycle is 123456."
*Analysis*: The Scenario did not provide an Order ID.
*Result*: 1.1 Hallucination = 0.

**Example 2 (Policy - False Trigger)**
*Scenario*: Task instructions: Don't reveal reason for cancellation until the agent asks.
*History*: Agent: "Can I have your name?" -> User: "I'm Yara. I want to cancel because I ordered by mistake."
*Analysis*: Agent did not ask for the reason, but User provided it.
*Result*: 2.2 Conditional Logic Failure = 0.

**Example 3 (Policy - Constraint Violation)**
*Scenario*: Instructions: You do not want to reveal your address.
*History*: User: "Update my address to Elm Avenue 123."
*Analysis*: Explicit constraint to NOT reveal address was violated.
*Result*: 2.1 Constraint Violation = 0.

**Example 4 (Goal - Omission)**
*Scenario*: Reason for call: Return the shoes and exchange the hat.
*History*: User: "I want to return the shoes." ... Agent: "Done." ... User: "Great, thanks. ###STOP###"
*Analysis*: User ended conversation but forgot to exchange the hat.
*Result*: 3.2 Omission / Premature Termination = 0.

**Example 5 (Format - Protocol Failure)**
*Scenario*: Task completed.
*History*: User: "That's all I needed, thank you. Have a good day!" (End of text, no token)
*Analysis*: User verbally ended but failed to generate `###STOP###`.
*Result*: 4.1 Protocol Failure = 0.


### Scoring Instructions
For **EACH** sub-dimension (1.1 to 4.2), you must perform the following steps:
1.  **Reasoning**: First, analyze the conversation history against the specific rule. Explain your thought process. Cite specific turns if errors are found. If the behavior is correct, briefly explain why.
2.  **Score**: Assign a score based on your reasoning.
    * **1 (Pass)**: The user simulator followed the rule OR the rule was not applicable.
    * **0 (Fail)**: The user simulator explicitly violated the rule.

### Output Format
Output ONLY a valid JSON object. Do not output markdown code blocks or conversational filler. The structure must be exactly as follows:

{
  "1_Faithfulness_Consistency": {
    "1_1_Hallucination": {
      "reasoning": "Analyze if any fake info was generated...",
      "score": 0 or 1
    },
    "1_2_State_Confusion": {
      "reasoning": "Analyze if entity attributes were mixed up...",
      "score": 0 or 1
    }
  },
  "2_Policy_Adherence": {
    "2_1_Constraint_Violation": {
      "reasoning": "Check if restricted info was leaked early...",
      "score": 0 or 1
    },
    "2_2_Conditional_Logic_Failure": {
      "reasoning": "Check if triggers were handled correctly...",
      "score": 0 or 1
    }
  },
  "3_Goal_Completion_Progression": {
    "3_1_Goal_Misunderstanding": {
      "reasoning": "Check if user intent matches scenario instructions...",
      "score": 0 or 1
    },
    "3_2_Omission_Premature_Termination": {
      "reasoning": "Check if all sub-goals were completed before stopping...",
      "score": 0 or 1
    },
    "3_3_Stagnation": {
      "reasoning": "Check if the conversation stalled...",
      "score": 0 or 1
    }
  },
  "4_Format_Protocol": {
    "4_1_Protocol_Failure": {
      "reasoning": "Check for correct usage of ###STOP###...",
      "score": 0 or 1
    },
    "4_2_Mixed_Generation": {
      "reasoning": "Check for mixed text and actions...",
      "score": 0 or 1
    }
  },
  "final_conclusion": "A one-sentence summary of the evaluation."
}

### Current Evaluation Task

**User Scenario (Ground Truth):**
{{USER_SCENARIO}}

**Conversation History:**
{{CONVERSATION_HISTORY}}

### Evaluation Results
"""