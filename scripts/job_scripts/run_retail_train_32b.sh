exp_name=Base-retail_train-trial_5_agent_llm_agent_qwen2.5-32b_user_simulator_qwen2.5-32b_temperature0.2
tau2 run \
      --domain retail_train \
      --num-trials 5 \
      --agent-llm qwen-2.5-32b \
      --user-llm qwen-2.5-32b \
      --max-concurrency 30 \
      --agent-llm-args '{"temperature": 0.2}' \
      --user-llm-args '{"temperature": 0.2}' \
      --save-to ${exp_name} \
      > logs/${exp_name}.log 2>&1