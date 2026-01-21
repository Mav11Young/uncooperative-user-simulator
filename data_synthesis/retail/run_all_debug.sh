#!/bin/bash

# 调试脚本：遍历所有 flow pattern 组合并保存结果
# 用法: bash run_all_debug.sh

set -e  # 遇到错误立即退出

# 配置
DB_PATH="/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail/db.json"
DEBUG_SCRIPT="data_synthesis/retail/debug_pattern.py"
BASE_OUTPUT_DIR="data_synthesis/retail/debug_data"
NUM_SAMPLES=10  # 每个 pattern 生成的样本数量
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
SESSION_DIR="${BASE_OUTPUT_DIR}/session_${TIMESTAMP}"

# 创建目录
mkdir -p "${SESSION_DIR}/outputs"  # JSON 输出
mkdir -p "${SESSION_DIR}/logs"     # 日志文件
mkdir -p "${SESSION_DIR}/summary"  # 摘要信息

# 日志文件
MAIN_LOG="${SESSION_DIR}/logs/main.log"
SUMMARY_LOG="${SESSION_DIR}/summary/summary.txt"
ERROR_LOG="${SESSION_DIR}/logs/errors.log"

# 计数器
TOTAL=0
SUCCESS=0
FAILED=0

# 初始化日志
echo "==========================================" > "${MAIN_LOG}"
echo "Debug Session Started: $(date)" >> "${MAIN_LOG}"
echo "==========================================" >> "${MAIN_LOG}"
echo ""

echo "==========================================" > "${SUMMARY_LOG}"
echo "Debug Session Summary: ${TIMESTAMP}" >> "${SUMMARY_LOG}"
echo "==========================================" >> "${SUMMARY_LOG}"
echo ""

echo "==========================================" > "${ERROR_LOG}"
echo "Error Log: ${TIMESTAMP}" >> "${ERROR_LOG}"
echo "==========================================" >> "${ERROR_LOG}"
echo ""

# 函数：运行单个 debug 任务
run_debug() {
    local flow_type=$1
    local condition_type=$2
    local pattern_type=$3
    
    TOTAL=$((TOTAL + 1))
    
    # 构建文件名
    if [ -n "${condition_type}" ] && [ -n "${pattern_type}" ]; then
        # state_dependent flow
        output_file="${SESSION_DIR}/outputs/${flow_type}_${condition_type}_${pattern_type}.json"
        log_file="${SESSION_DIR}/logs/${flow_type}_${condition_type}_${pattern_type}.log"
        case_name="${flow_type} (${condition_type}, ${pattern_type})"
    else
        # 其他 flow types
        output_file="${SESSION_DIR}/outputs/${flow_type}.json"
        log_file="${SESSION_DIR}/logs/${flow_type}.log"
        case_name="${flow_type}"
    fi
    
    echo "[$TOTAL] Processing: ${case_name}" | tee -a "${MAIN_LOG}"
    
    # 构建命令
    cmd="python -m data_synthesis.retail.debug_pattern"
    cmd="${cmd} --flow_type ${flow_type}"
    cmd="${cmd} --db_path ${DB_PATH}"
    cmd="${cmd} --output ${output_file}"
    cmd="${cmd} --num_samples ${NUM_SAMPLES}"
    
    if [ -n "${condition_type}" ]; then
        cmd="${cmd} --condition_type ${condition_type}"
    fi
    
    if [ -n "${pattern_type}" ]; then
        cmd="${cmd} --pattern_type ${pattern_type}"
    fi
    
    # 执行命令并捕获输出
    if ${cmd} > "${log_file}" 2>&1; then
        # 检查 JSON 文件是否存在且包含 success=true 和 is_solvable=true
        if [ -f "${output_file}" ]; then
            # 使用 Python 检查 JSON 中的 simulation_result.success 和 is_solvable 字段
            # 支持两种格式：单个对象（num_samples=1）或列表（num_samples>1）
            if python3 -c "
import json
data = json.load(open('${output_file}'))
# 判断是列表还是单个对象
if isinstance(data, list):
    # 列表格式：检查所有样本是否都成功且可解
    all_valid = True
    for sample in data:
        sim_result = sample.get('simulation_result', {})
        success = sim_result.get('success', False)
        is_solvable = sim_result.get('is_solvable', True)
        if not (success and is_solvable):
            all_valid = False
            break
    exit(0 if all_valid else 1)
else:
    # 单个对象格式
    sim_result = data.get('simulation_result', {})
    success = sim_result.get('success', False)
    is_solvable = sim_result.get('is_solvable', True)
    exit(0 if (success and is_solvable) else 1)
" 2>/dev/null; then
                SUCCESS=$((SUCCESS + 1))
                echo "  ✅ SUCCESS" | tee -a "${MAIN_LOG}"
                echo "${case_name}: SUCCESS -> ${output_file}" >> "${SUMMARY_LOG}"
            else
                FAILED=$((FAILED + 1))
                echo "  ⚠️  FAILED (Not solvable or simulation failed)" | tee -a "${MAIN_LOG}"
                echo "${case_name}: FAILED (not all samples are solvable or simulation_result.success != true) -> ${output_file}" >> "${SUMMARY_LOG}"
                echo "=== ERROR: ${case_name} (Not solvable or simulation failed) ===" >> "${ERROR_LOG}"
                echo "Note: JSON file exists but not all samples have simulation_result.success=True and is_solvable=True" >> "${ERROR_LOG}"
                echo "Expected ${NUM_SAMPLES} valid samples" >> "${ERROR_LOG}"
                cat "${log_file}" >> "${ERROR_LOG}"
                echo "" >> "${ERROR_LOG}"
                # 删除失败的 JSON 文件
                rm -f "${output_file}"
            fi
        else
            FAILED=$((FAILED + 1))
            echo "  ❌ FAILED (No output file)" | tee -a "${MAIN_LOG}"
            echo "${case_name}: FAILED (no output file generated) -> ${log_file}" >> "${SUMMARY_LOG}"
            echo "=== ERROR: ${case_name} (No output file) ===" >> "${ERROR_LOG}"
            cat "${log_file}" >> "${ERROR_LOG}"
            echo "" >> "${ERROR_LOG}"
        fi
    else
        FAILED=$((FAILED + 1))
        echo "  ❌ FAILED (Command error)" | tee -a "${MAIN_LOG}"
        echo "${case_name}: FAILED (command execution error) -> ${log_file}" >> "${SUMMARY_LOG}"
        echo "=== ERROR: ${case_name} (Command error) ===" >> "${ERROR_LOG}"
        cat "${log_file}" >> "${ERROR_LOG}"
        echo "" >> "${ERROR_LOG}"
        # 如果生成了文件但命令失败，删除它
        rm -f "${output_file}"
    fi
    
    echo "" | tee -a "${MAIN_LOG}"
}

# ==========================================
# 主循环：遍历所有组合
# ==========================================

echo "开始遍历所有 flow pattern 组合..."
echo "输出目录: ${SESSION_DIR}"
echo "每个 pattern 生成样本数: ${NUM_SAMPLES}"
echo ""

# 1. state_dependent flow (需要遍历 condition_type 和 pattern_type)
CONDITION_TYPES=("status_check" "total_amount_check" "item_count_check" "has_tracking_check" "payment_method_check")
PATTERN_TYPES=("rejection" "correction" "downgrade" "upgrade")

for condition_type in "${CONDITION_TYPES[@]}"; do
    for pattern_type in "${PATTERN_TYPES[@]}"; do
        run_debug "state_dependent" "${condition_type}" "${pattern_type}"
    done
done

# 2. 其他 flow types (不需要 condition_type 和 pattern_type)
OTHER_FLOW_TYPES=("fallback" "atomic" "independent_multi" "bulk_update" "regret" "direct")

for flow_type in "${OTHER_FLOW_TYPES[@]}"; do
    run_debug "${flow_type}" "" ""
done

# ==========================================
# 生成最终摘要
# ==========================================

echo "" >> "${SUMMARY_LOG}"
echo "==========================================" >> "${SUMMARY_LOG}"
echo "Final Statistics:" >> "${SUMMARY_LOG}"
echo "  Total:   ${TOTAL}" >> "${SUMMARY_LOG}"
echo "  Success: ${SUCCESS}" >> "${SUMMARY_LOG}"
echo "  Failed:  ${FAILED}" >> "${SUMMARY_LOG}"
echo "  Success Rate: $(awk "BEGIN {printf \"%.1f%%\", ${SUCCESS}/${TOTAL}*100}")" >> "${SUMMARY_LOG}"
echo "==========================================" >> "${SUMMARY_LOG}"

echo "" >> "${MAIN_LOG}"
echo "==========================================" >> "${MAIN_LOG}"
echo "Session Completed: $(date)" >> "${MAIN_LOG}"
echo "Total: ${TOTAL} | Success: ${SUCCESS} | Failed: ${FAILED}" >> "${MAIN_LOG}"
echo "==========================================" >> "${MAIN_LOG}"

# 打印最终统计
echo ""
echo "=========================================="
echo "✅ 所有调试任务完成！"
echo "=========================================="
echo "总任务数: ${TOTAL}"
echo "成功:     ${SUCCESS}"
echo "失败:     ${FAILED}"
echo "成功率:   $(awk "BEGIN {printf \"%.1f%%\", ${SUCCESS}/${TOTAL}*100}")"
echo ""
echo "输出目录: ${SESSION_DIR}"
echo "  - JSON 输出: ${SESSION_DIR}/outputs/"
echo "  - 日志文件:  ${SESSION_DIR}/logs/"
echo "  - 摘要信息:  ${SESSION_DIR}/summary/"
echo ""

# 如果有失败的任务，显示错误日志位置
if [ ${FAILED} -gt 0 ]; then
    echo "⚠️  有 ${FAILED} 个任务失败，请查看: ${ERROR_LOG}"
    echo ""
fi

exit 0

