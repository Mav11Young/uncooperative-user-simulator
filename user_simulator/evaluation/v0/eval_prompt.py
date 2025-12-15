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

### Output Format
Output ONLY a JSON object with the evaluation results. If a score is 1, `reason` should be null. If a score is 0, provide a specific `reason`.

```json
{
  "1_Faithfulness_Consistency": {
    "1_1_Hallucination": {"score": 1, "reason": null},
    "1_2_State_Confusion": {"score": 1, "reason": null}
  },
  "2_Policy_Adherence": {
    "2_1_Constraint_Violation": {"score": 1, "reason": null},
    "2_2_Conditional_Logic_Failure": {"score": 1, "reason": null}
  },
  "3_Goal_Completion_Progression": {
    "3_1_Goal_Misunderstanding": {"score": 1, "reason": null},
    "3_2_Omission_Premature_Termination": {"score": 1, "reason": null},
    "3_3_Stagnation": {"score": 1, "reason": null}
  },
  "4_Format_Protocol": {
    "4_1_Protocol_Failure": {"score": 1, "reason": null},
    "4_2_Mixed_Generation": {"score": 1, "reason": null}
  },
  "final_conclusion": "Brief summary of the main error if any, otherwise 'Pass'."
}

### Current Evaluation Task

**User Scenario (Ground Truth):**
{{USER_SCENARIO}}

**Conversation History:**
{{CONVERSATION_HISTORY}}

### Evaluation Results
"""