#!/usr/bin/env bash

# 要运行的主脚本路径（你自己的）
TARGET_SCRIPT="/public/home/sjtu_yangzixu/workspace/MultiAgent/UncComm/Tau2-bench/scripts/job_scripts/run_all_baseline.sh"

# 无限循环直到脚本正常退出（exit code == 0）
while true; do
    echo "=== Starting $TARGET_SCRIPT ==="
    bash "$TARGET_SCRIPT"
    EXIT_CODE=$?

    if [ $EXIT_CODE -eq 0 ]; then
        echo "=== Script completed successfully (exit code 0). Exiting supervisor. ==="
        exit 0
    else
        echo "=== Script crashed or exited with code $EXIT_CODE ==="
        echo "=== Restarting in 30 seconds... ==="
        sleep 30
    fi
done
