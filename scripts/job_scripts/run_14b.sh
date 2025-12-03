#  tau2 run \
#        --domain retail \
#        --num-trials 5 \
#        --agent-llm qwen-2.5-72b \
#        --user-llm qwen-2.5-72b \
#        --save-to baseline_retail_trial_5_llm_agent_qwen2.5-72b_user_simulator_qwen2.5-72b_temperature1 

#  tau2 run \
#        --domain airline \
#        --num-trials 5 \
#        --agent-llm qwen-2.5-72b \
#        --user-llm qwen-2.5-72b \
#        --save-to baseline_airline_trial_5_llm_agent_qwen2.5-72b_user_simulator_qwen2.5-72b_temperature1 

 tau2 run \
       --domain retail \
       --num-trials 5 \
       --agent llm_agent_react \
       --agent-llm qwen-2.5-14b \
       --user-llm qwen-2.5-14b \
       --save-to ReAct_retail_trial_5_agent_react_llm_agent_qwen2.5-14b_user_simulator_qwen2.5-14b_temperature1 

 tau2 run \
       --domain airline \
       --num-trials 5 \
       --agent llm_agent_react \
       --agent-llm qwen-2.5-14b \
       --user-llm qwen-2.5-14b \
       --save-to ReAct_airline_trial_5_agent_react_llm_agent_qwen2.5-14b_user_simulator_qwen2.5-14b_temperature1 