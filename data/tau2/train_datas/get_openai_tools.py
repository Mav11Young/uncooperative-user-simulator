import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
from data.tau2.train_datas.utils import Task, Action
import json


from tau2.registry import RegistryInfo, registry

for domain in ["airline", "mock", "retail", "telecom"]:
    # domain = "retail"
    openai_tools_file = f"data/tau2/train_datas/{domain}/openai_tools.json"
    os.makedirs(os.path.dirname(openai_tools_file), exist_ok=True)
    environment_constructor = registry.get_env_constructor(domain)
    environment = environment_constructor()
    tools=environment.get_tools()
    openai_tools = [tool.openai_schema for tool in tools] if tools else None
    with open(openai_tools_file, "w") as f:
        json.dump(openai_tools, f, indent=4)