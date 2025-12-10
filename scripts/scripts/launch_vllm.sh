
gpus=0,1,2,3,4,5,6,7
CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
    --model /public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-72B-Instruct \
    --enable-auto-tool-choice \
    --tool-call-parser "pythonic" \
    --tensor-parallel-size 8 \
    --host 0.0.0.0 \
    --port 8000 \
    > /public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/scripts/scripts/vllm_qwen2.5-72b.log 2>&1