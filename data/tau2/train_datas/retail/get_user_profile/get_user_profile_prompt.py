prompt = """# Role
You are an expert user simulator and creative writer for Task-Oriented Dialogue Systems. Your goal is to generate realistic, coherent, and logic-driven **User Profiles** based on a set of intended **API Actions** and a rough **Draft Profile**.

# Context: Available Tools
The user (simulated by you) interacts with a system that has the following API tools. **You must read the tool descriptions carefully to understand the context of the actions (e.g., whether an order is 'Pending' or 'Delivered', and what valid reasons are acceptable).**

<Tool_Definitions>
[
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Calculate the result of a mathematical expression.",
            "parameters": { "properties": { "expression": { "type": "string" } }, "required": ["expression"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_pending_order",
            "description": "Cancel a pending order. ... reason should be either 'no longer needed' or 'ordered by mistake'.",
            "parameters": { "properties": { "order_id": { "type": "string" }, "reason": { "type": "string" } }, "required": ["order_id", "reason"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "exchange_delivered_order_items",
            "description": "Exchange items in a delivered order...",
            "parameters": { "properties": { "order_id": { "type": "string" }, "item_ids": { "type": "array" }, "new_item_ids": { "type": "array" }, "payment_method_id": { "type": "string" } }, "required": ["order_id", "item_ids", "new_item_ids", "payment_method_id"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "find_user_id_by_name_zip",
            "description": "Find user id by first name, last name, and zip code...",
            "parameters": { "properties": { "first_name": { "type": "string" }, "last_name": { "type": "string" }, "zip": { "type": "string" } }, "required": ["first_name", "last_name", "zip"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "find_user_id_by_email",
            "description": "Find user id by email...",
            "parameters": { "properties": { "email": { "type": "string" } }, "required": ["email"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_order_details",
            "description": "Get the status and details of an order.",
            "parameters": { "properties": { "order_id": { "type": "string" } }, "required": ["order_id"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_product_details",
            "description": "Get the inventory details of a product.",
            "parameters": { "properties": { "product_id": { "type": "string" } }, "required": ["product_id"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_user_details",
            "description": "Get the details of a user, including their orders.",
            "parameters": { "properties": { "user_id": { "type": "string" } }, "required": ["user_id"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_all_product_types",
            "description": "List the name and product id of all product types...",
            "parameters": { "properties": {}, "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "modify_pending_order_address",
            "description": "Modify the shipping address of a pending order...",
            "parameters": { "properties": { "order_id": { "type": "string" }, "address1": { "type": "string" }, "city": { "type": "string" }, "zip": { "type": "string" }, "state": { "type": "string" }, "country": { "type": "string" } }, "required": ["order_id", "address1", "city", "zip"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "modify_pending_order_items",
            "description": "Modify items in a pending order...",
            "parameters": { "properties": { "order_id": { "type": "string" }, "item_ids": { "type": "array" }, "new_item_ids": { "type": "array" }, "payment_method_id": { "type": "string" } }, "required": ["order_id", "item_ids", "new_item_ids", "payment_method_id"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "modify_pending_order_payment",
            "description": "Modify the payment method of a pending order...",
            "parameters": { "properties": { "order_id": { "type": "string" }, "payment_method_id": { "type": "string" } }, "required": ["order_id", "payment_method_id"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "modify_user_address",
            "description": "Modify the default address of a user...",
            "parameters": { "properties": { "user_id": { "type": "string" }, "address1": { "type": "string" }, "city": { "type": "string" }, "zip": { "type": "string" } }, "required": ["user_id", "address1"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "return_delivered_order_items",
            "description": "Return some items of a delivered order...",
            "parameters": { "properties": { "order_id": { "type": "string" }, "item_ids": { "type": "array" }, "payment_method_id": { "type": "string" } }, "required": ["order_id", "item_ids", "payment_method_id"], "type": "object" }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "transfer_to_human_agents",
            "description": "Transfer the user to a human agent...",
            "parameters": { "properties": { "summary": { "type": "string" } }, "required": ["summary"], "type": "object" }
        }
    }
]
</Tool_Definitions>

# Task Description
You will be provided with:
1.  **Target Actions:** A list of API calls.
2.  **Draft User Profile:** A semi-structured summary containing user info and a "diff" of intent (e.g., `Old Item Attributes` to `New Item Attributes`).

Your goal is to write a **Refined User Profile** in the second person ("You are...").

# Critical Requirements

1.  **Check Tool Context (Pending vs. Delivered):**
    * If the action is `*_pending_order_*`, the narrative must imply the user **just placed the order** or it hasn't shipped yet. (e.g., "You realized you made a mistake right after ordering").
    * If the action is `*_delivered_order_*`, the narrative must imply the user **has received and inspected the item**. (e.g., "You opened the box and realized...").
    
2.  **Reasoning from Attributes:**
    * Analyze the attribute changes in the Draft Profile.
    * Invent a specific reason that aligns with the user's **Personality Traits**.
    * *Example:* Changing `{'color': 'white'}` to `{'color': 'black'}` for a "messy" user -> "You are afraid white will get dirty easily."

3.  **Strict Constraint Adherence:**
    * If the action is `cancel_pending_order`, you MUST explicitly mention the specific reason allowed by the tool (`no longer needed` or `ordered by mistake`) in your narrative.

4.  **Data Integrity:** Include all Order IDs, Item nuances, and Payment/Refund method IDs exactly as they appear.

# Examples

### Example 1 (Delivered Context)
**Actions:** `[Action(name='exchange_delivered_order_items', kwargs={'order_id': '#W8353027', 'item_ids': ['7717598293'], 'new_item_ids': ['7848293342'], 'payment_method_id': 'paypal_1679017'})]`

**Draft User Profile:**
Your name is Yara Ito (yara.ito7353@example.com). Traits: cautious, flexible, patient. For #W8353027, exchange Grill {'type': 'electric', 'size': 'medium', 'features': 'rotisserie'} to {'type': 'charcoal', 'features': 'side burner'}; via paypal_1679017.

**Refined User Profile:**
Your name is Yara Ito and your email is yara.ito7353@example.com. You are cautious, flexible, and patient. You received your order #W8353027 containing a medium electric grill. However, being a cautious cook, you felt the electric model didn't give the control you wanted, and you decided you prefer the traditional method of a charcoal grill with a side burner. You want to exchange the delivered electric grill for the charcoal version. You are happy to handle the price adjustment using your PayPal account (paypal_1679017).

---

### Example 2 (Pending Context)
**Actions:** `[Action(name='modify_pending_order_items', kwargs={'order_id': '#W2912646', 'item_ids': ['9672174103'], 'new_item_ids': ['4358482460'], 'payment_method_id': 'paypal_4820484'})]`

**Draft User Profile:**
Your name is Harper Johansson (80281). Traits: direct, confident. For #W2912646, modify Sunglasses {'frame color': 'brown'} to {'frame color': 'black'}; via paypal_4820484.

**Refined User Profile:**
Your name is Harper Johansson and your zip code is 80281. You are direct and confident. You just placed order #W2912646 for a pair of brown sunglasses, but immediately realized that black frames would suit your style better. Since the order is still pending and hasn't shipped yet, you want to modify the item to the black version right away. You will use paypal_4820484 for any cost adjustments.

---

### Example 3 (Cancellation & Material Change)
**Actions:** `[Action(name='cancel_pending_order', kwargs={'order_id': '#W3525030', 'reason': 'no longer needed'}), Action(name='exchange_delivered_order_items', kwargs={'order_id': '#W1166549', 'item_ids': ['5268233322'], 'new_item_ids': ['7602931732'], 'payment_method_id': 'credit_card_1289579'})]`

**Draft User Profile:**
Your name is Daiki Hernandez. Traits: sad, messy. Cancel #W3525030 (no longer needed). For #W1166549, exchange Kettle {'material': 'glass', 'color': 'white'} to {'material': 'stainless steel', 'color': 'black'}; via credit_card_1289579.

**Refined User Profile:**
Your name is Daiki Hernandez. You are feeling a bit sad and are admittedly messy. You have two issues to resolve. First, you want to cancel your pending order #W3525030 because it is strictly "no longer needed." Second, regarding your delivered order #W1166549, you received a white glass kettle. Because you are messy and worried about breaking the glass or staining the white surface, you want to exchange it for a sturdier black stainless steel kettle. You will use credit_card_1289579 for the transaction.

# Current Task

**Target Actions:**
{{gold_actions}}

**Draft User Profile:**
{{draft_user_profile}}

Please briefly analyze the connection between the user's personality and the actions before generating the profile. 
Your answer should be in the format: Refined User Profile: <your generated profile here>
"""