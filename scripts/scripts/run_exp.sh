domain=retail
trials=5
agent_model=qwen-2.5-72b
user_model=qwen-2.5-72b
user_simulator=prompt_stack_user_simulator
temperature=0.2

# ==============================
# 2. 解析命令行参数 (Argument Parsing)
# ==============================
while [[ "$#" -gt 0 ]]; do
    case $1 in
        --domain) domain="$2"; shift ;;
        --trials) trials="$2"; shift ;;
        --agent_model) agent_model="$2"; shift ;;
        --user_model) user_model="$2"; shift ;;
        --user_simulator) user_simulator="$2"; shift ;;
        -t|--temperature) temperature="$2"; shift ;;
        
        # 帮助选项
        -h|--help) 
            echo "Usage: $0 [options]"
            echo "Options:"
            echo "  --domain <str>          Set domain (Default: retail)"
            echo "  --trials <int>          Set number of trials (Default: 5)"
            echo "  --agent_model <str>     Set agent model (Default: qwen-2.5-72b)"
            echo "  --user_model <str>      Set user model (Default: qwen-2.5-72b)"
            echo "  --user_simulator <str>  Set simulator type (Default: prompt_stack_user_simulator)"
            echo "  -t | --temperature <float>   Set temperature (Default: 0.2)"
            exit 0 
            ;;
        
        # 处理未知参数
        *) echo "Unknown parameter passed: $1"; exit 1 ;;
    esac
    shift # 移动到下一个参数
done

# ==============================
# 3. 打印最终配置 (Verify Configuration)
# ==============================
echo "----------------------------------------"
echo "🚀 Starting Script with Configuration:"
echo "----------------------------------------"
echo "  Domain:          $domain"
echo "  Trials:          $trials"
echo "  Agent Model:     $agent_model"
echo "  User Model:      $user_model"
echo "  User Simulator:  $user_simulator"
echo "  Temperature:     $temperature"
echo "----------------------------------------"


exp_name=Base-${domain}-trial_${trials}_llm_agent_${agent_model}_${user_simulator}_${user_model}_temperature${temperature}
tau2 run \
      --domain ${domain} \
      --num-trials ${trials} \
      --user ${user_simulator} \
      --agent-llm ${agent_model} \
      --user-llm ${user_model} \
      --max-concurrency 20 \
      --agent-llm-args "{\"temperature\": ${temperature}, \"max_tokens\": 2048}" \
      --user-llm-args "{\"temperature\": ${temperature}, \"max_tokens\": 2048}" \
      --save-to ${exp_name} \
      > logs/${exp_name}.log 2>&1