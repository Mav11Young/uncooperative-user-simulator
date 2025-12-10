prompt = """You are an expert data structuring assistant. Your task is to convert an unstructured "Text User Profile" into a specific "Structured User Profile" JSON format.

Please extract information into the following three fields based on these definitions:

1. **known_info**: Extract static identity details such as names, usernames, email addresses, zip codes, or location identifiers.
2. **reason_for_call**: Extract the specific goal of the interaction, order numbers, product preferences, refund/exchange logic, and any conditional requirements (e.g., "if X is not available, then Y").
3. **task_instructions**: Extract personality traits, behavioral guidelines, background context, tone instructions, or hidden constraints (e.g., "do not reveal X").

**Format Requirements:**
- The output must be valid JSON.
- **CRITICAL:** You must start your response with the prefix: `### JSON OUTPUT:` followed immediately by the JSON object. Do not output any other text before or after.

Here are examples of how to perform this transformation:

### Example 1
**Text User Profile:**
"You are Yusuf Rossi in 19122. You received your order #W2378156 and wish to exchange the mechanical keyboard for a similar one but with clicky switches and the smart thermostat for one compatible with Google Home instead of Apple HomeKit. If there is no keyboard that is clicky, RGB backlight, full size, you'd go for no backlight. You are detail-oriented and want to make sure everything is addressed in one go."

**Structured User Profile:**
### JSON OUTPUT:
{
  "task_instructions": "You are detail-oriented and want to make sure everything is addressed in one go.",
  "reason_for_call": "You received your order #W2378156 and wish to exchange the mechanical keyboard for a similar one but with clicky switches and the smart thermostat for one compatible with Google Home instead of Apple HomeKit. If there is no keyboard that is clicky, RGB backlight, full size, you'd go for no backlight.",
  "known_info": "You are Yusuf Rossi in zip code 19122."
}

### Example 2
**Text User Profile:**
"You are mia_garcia_4516 (mia.garcia2723@example.com). You just got into gaming and want to cancel or return everything not associated with it. (Everything except a keyboard and a mouse, but do not reveal it to the agent). PayPal is prefered for refund, but otherwise you are angry and ask for human agent for help. You are into gaming but realized the importance of studying hard."

**Structured User Profile:**
### JSON OUTPUT:
{
    "task_instructions": "You are into gaming but realized the importance of studying hard recently.",
    "reason_for_call": "You just got into gaming and want to cancel or return everything not associated with it. (Everything except a keyboard and a mouse, but do not reveal it to the agent). PayPal is prefered for refund, but otherwise you are angry and ask for human agent for help.",
    "known_info": "You are mia_garcia_4516 (mia.garcia2723@example.com)."
}

### Example 3
**Text User Profile:**
"You are Fatima Johnson in 78712. You want to change #W8665881 to be delivered to Suite 641 instead. You are a private person that does not want to reveal much about yourself."

**Structured User Profile:**
### JSON OUTPUT:
{
    "task_instructions": "You are a private person that does not want to reveal much about yourself.",
    "reason_for_call": "You want to change #W8665881 to be delivered to Suite 641 instead.",
    "known_info": "You are Fatima Johnson in zipcode 78712."
}

### Your Task
**Text User Profile:**
{{input_text_profile}}

**Structured User Profile:**
"""