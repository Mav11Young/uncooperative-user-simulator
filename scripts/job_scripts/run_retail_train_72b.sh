domain=retail
trials=5
agent_model=qwen-2.5-72b
user_model=qwen-2.5-72b

exp_name=Base-${domain}-trial_${trials}_agent_llm_agent_${agent_model}_user_simulator_${user_model}_temperature0.2
tau2 run \
      --domain ${domain} \
      --num-trials ${trials} \
      --agent-llm ${agent_model} \
      --user-llm ${user_model} \
      --max-concurrency 30 \
      --agent-llm-args '{"temperature": 0.2}' \
      --user-llm-args '{"temperature": 0.2}' \
      --save-to ${exp_name} \
      > logs/${exp_name}.log 2>&1