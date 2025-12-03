from openai import OpenAI
 
api_key = "sk-BOmS9fmMZiHYec3D6b3eF34d229348Df8dD9357f10F0F2B8"
api_base = "https://api.xi-ai.cn/v1"
client = OpenAI(api_key=api_key, base_url=api_base)
 
completion = client.chat.completions.create(
  model="deepseek-v3.2",
  messages=[
    {"role": "system", "content": "You are a helpful assistant."},
    {"role": "user", "content": "Hello!"}
  ]
)
 
print(completion.choices[0].message)