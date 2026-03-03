import json
from typing import Dict, Any
from tau2.environment.tool import Tool
from tau2.data_model.tasks import StructuredUserInstructions
from tau2.user.non_cooperative import augment_with_unavailable_service

# Mock Tool
def mock_func(param: str) -> str:
    """A mock function."""
    return param

mock_tool = Tool(func=mock_func)

# Mock Instructions
instructions = StructuredUserInstructions(
    domain="test",
    reason_for_call="testing",
    task_instructions="I want to book a flight."
)

print("Original instructions:", instructions.task_instructions)

# Run augmentation
try:
    augmented = augment_with_unavailable_service(instructions, [mock_tool])
    print("\nAugmented instructions:", augmented.task_instructions)
except Exception as e:
    print(f"\nError: {e}")





