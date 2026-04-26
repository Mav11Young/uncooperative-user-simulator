#!/usr/bin/env bash

set -euo pipefail

# All config from env with defaults; export for uvicorn/child processes
export AGENT_BACKEND="${AGENT_BACKEND:-openai}"
export AGENT_MODEL_ID="${AGENT_MODEL_ID:-gpt-4.1-mini}"
export AGENT_OPENAI_BASE_URL="${AGENT_OPENAI_BASE_URL:-${OPENAI_API_BASE:-}}"
export AGENT_OPENAI_API_KEY="${AGENT_OPENAI_API_KEY:-${OPENAI_API_KEY:-}}"
export EVALUATOR_VLLM_URL="${EVALUATOR_VLLM_URL:-http://127.0.0.1:8007/v1}"
export DEBUG_MODE="${DEBUG_MODE:-true}"
export SESSION_MANAGER_HOST="${SESSION_MANAGER_HOST:-127.0.0.1}"
export SESSION_MANAGER_PORT="${SESSION_MANAGER_PORT:-8010}"
export SESSION_MAIN_TASK_NAME="${SESSION_MAIN_TASK_NAME:-Base-retail_train_new-train-SessionManager}"
export SESSION_SIMULATION_FILE_NAME="${SESSION_SIMULATION_FILE_NAME:-simulation.json}"
# Per-session JSON logs: data/session_client/<SESSION_EXP_NAME>/<run_name>/<session_id>/data.json
export SESSION_EXP_NAME="${SESSION_EXP_NAME:-default}"
export SESSION_CLIENT_DATA_ROOT="${SESSION_CLIENT_DATA_ROOT:-}"

HOST="${SESSION_MANAGER_HOST}"
PORT="${SESSION_MANAGER_PORT}"

echo "Starting Tau2 Session Manager on ${HOST}:${PORT} ..."
uvicorn src.tau2.session_manager.service:app --host "${HOST}" --port "${PORT}"

