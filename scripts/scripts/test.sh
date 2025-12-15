# 1. 在后台启动脚本
bash scripts/scripts/launch_vllm_32B.sh &

# 2. 立即保存上一个后台进程的 PID ($! 代表 Last background PID)
TARGET_PID=$!

echo "vLLM process started with PID: $TARGET_PID"
echo "Waiting for 12000 seconds..."

# 3. 等待指定时间
sleep 12000

# 4. 时间到，杀掉该进程
echo "Time is up. Killing process $TARGET_PID..."

# 检查进程是否还在运行，如果在则杀掉
if ps -p $TARGET_PID > /dev/null; then
    kill $TARGET_PID
    # 如果有时候 kill 不掉，可以尝试强制杀进程： kill -9 $TARGET_PID
    echo "Process $TARGET_PID killed."
else
    echo "Process $TARGET_PID has already finished."
fi

bash scripts/scripts/launch_vllm_14B.sh
