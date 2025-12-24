import json
import os
from pathlib import Path
from typing import Dict, Any, List

# Paths
MULTIWOZ_DATA_PATH = Path("/public/home/sjtu_yangzixu/tzy_workspace/MultiWOZ2.4/data/MULTIWOZ2.4/data.json")
OUTPUT_PATH = Path("/public/home/sjtu_yangzixu/tzy_workspace/tau2-bench/data/tau2/domains/multiwoz/tasks.json")

def format_goal_message(goal: Dict[str, Any]) -> str:
    """Format the goal message into a natural language instruction."""
    message_lines = goal.get("message", [])
    if isinstance(message_lines, list):
        # Remove HTML tags if present (e.g. <span class='emphasis'>)
        text = " ".join(message_lines)
        text = text.replace("<span class='emphasis'>", "").replace("</span>", "")
        return text
    return str(message_lines)

def convert_dialogue_to_task(dialogue_id: str, dialogue_data: Dict[str, Any], index: int) -> Dict[str, Any]:
    goal = dialogue_data.get("goal", {})
    
    # Construct task instructions
    instruction_text = format_goal_message(goal)
    
    # Identify domains involved
    domains = [d for d, active in goal.get("topic", {}).items() if active]
    domain_str = ", ".join(domains) if domains else "general"

    # Construct known info (mocked user info for now)
    known_info = "You are a tourist in Cambridge."

    return {
        "id": str(index),
        "source_id": dialogue_id,
        "description": {
            "purpose": f"MultiWOZ dialogue {dialogue_id}",
            "relevant_policies": None,
            "notes": None
        },
        "user_scenario": {
            "persona": None,
            "instructions": {
                "task_instructions": instruction_text,
                "domain": "multiwoz",
                "reason_for_call": f"I need help with {domain_str}.",
                "known_info": known_info,
                "unknown_info": None
            }
        },
        "initial_state": None,
        "evaluation_criteria": {
            "actions": [],
            "communicate_info": [],
            "nl_assertions": []
        },
        "annotations": None
    }

def main():
    print(f"Loading MultiWOZ data from {MULTIWOZ_DATA_PATH}...")
    with open(MULTIWOZ_DATA_PATH, "r") as f:
        data = json.load(f)

    tasks = []
    print(f"Converting {len(data)} dialogues...")
    
    # Limit to first 100 for testing purposes, or remove limit for full conversion
    for i, (dialogue_id, dialogue_data) in enumerate(data.items()):
        if i >= 100: 
            break
        task = convert_dialogue_to_task(dialogue_id, dialogue_data, i)
        tasks.append(task)

    print(f"Saving {len(tasks)} tasks to {OUTPUT_PATH}...")
    with open(OUTPUT_PATH, "w") as f:
        json.dump(tasks, f, indent=4)
    print("Done.")

if __name__ == "__main__":
    main()

