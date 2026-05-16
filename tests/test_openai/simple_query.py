import os
from openai import OpenAI

api_key = os.environ.get("OPENAI_API_KEY", "")
api_base = os.environ.get("OPENAI_API_BASE", "https://api.openai.com/v1")

if not api_key:
    raise ValueError("Please set OPENAI_API_KEY environment variable")

client = OpenAI(api_key=api_key, base_url=api_base)

completion = client.chat.completions.create(
    model=os.environ.get("TEST_MODEL", "gpt-4.1"),
    messages=[
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Hello!"},
    ],
)

print(completion.choices[0].message)
