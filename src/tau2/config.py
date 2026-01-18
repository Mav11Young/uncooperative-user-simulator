# SIMULATION
DEFAULT_MAX_STEPS = 100
DEFAULT_MAX_ERRORS = 10
DEFAULT_SEED = 300
DEFAULT_MAX_CONCURRENCY = 10
DEFAULT_NUM_TRIALS = 1
DEFAULT_SAVE_TO = None
DEFAULT_LOG_LEVEL = "ERROR"

# LLM
DEFAULT_AGENT_IMPLEMENTATION = "llm_agent"
DEFAULT_USER_IMPLEMENTATION = "user_simulator"
DEFAULT_LLM_AGENT = "gpt-4.1"
DEFAULT_LLM_USER = "gpt-4.1"
DEFAULT_LLM_TEMPERATURE_AGENT = 1.0
DEFAULT_LLM_TEMPERATURE_USER = 1.0
DEFAULT_LLM_ARGS_AGENT = {"temperature": DEFAULT_LLM_TEMPERATURE_AGENT}
DEFAULT_LLM_ARGS_USER = {"temperature": DEFAULT_LLM_TEMPERATURE_USER}

DEFAULT_LLM_NL_ASSERTIONS = "gpt-4o-mini"
DEFAULT_LLM_NL_ASSERTIONS_TEMPERATURE = 0.0
DEFAULT_LLM_NL_ASSERTIONS_ARGS = {"temperature": DEFAULT_LLM_NL_ASSERTIONS_TEMPERATURE}

DEFAULT_LLM_ENV_INTERFACE = "gpt-4.1"
DEFAULT_LLM_ENV_INTERFACE_TEMPERATURE = 0.0
DEFAULT_LLM_ENV_INTERFACE_ARGS = {"temperature": DEFAULT_LLM_ENV_INTERFACE_TEMPERATURE}

# LITELLM
DEFAULT_MAX_RETRIES = 3
LLM_CACHE_ENABLED = False
DEFAULT_LLM_CACHE_TYPE = "redis"

# REDIS CACHE
REDIS_HOST = "localhost"
REDIS_PORT = 6379
REDIS_PASSWORD = ""
REDIS_PREFIX = "tau2"
REDIS_CACHE_VERSION = "v1"
REDIS_CACHE_TTL = 60 * 60 * 24 * 30

# LANGFUSE
USE_LANGFUSE = False  # If True, make sure all the env variables are set for langfuse.

# API
API_PORT = 8000

# VLLM - Local model configuration
# Map model names to their local paths
LOCAL_MODEL_PATHS = {
    "qwen-2.5-72b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-72B-Instruct",
    "qwen-2.5-32b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-32B-Instruct",
    "qwen-2.5-14b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-14B-Instruct",
    "qwen-2.5-7b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-7B-Instruct",
    "qwen-2.5-3b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-3B-Instruct",
    "qwen-2.5-1.5b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-1.5B-Instruct",
    "qwen-2.5-0.5b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-0.5B-Instruct",
    "qwen3-4b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-4B",
    "qwen3-8b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-8B",
    "qwen3-14b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-14B",
    "qwen3-32b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-32B",
    "qwen3-moe-30b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-30B-A3B-Instruct-2507",
    "qwen3-moe-235b": "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-235B-A22B-Instruct-2507"
}

# Map model names to the model identifier expected by vLLM server
# If not specified, will use the model path
# This is useful when vLLM server is started with --served-model-name
VLLM_MODEL_NAMES = {
    "qwen-2.5-72b": None,  # None means use model path, or specify the served model name
    "qwen-2.5-32b": None,
    "qwen-2.5-14b": None,
    "qwen-2.5-7b": None,
    "qwen-2.5-3b": None,
    "qwen-2.5-1.5b": None,
    "qwen-2.5-0.5b": None,   
    "qwen3-4b": None,
    "qwen3-8b": None,
    "qwen3-14b": None,
    "qwen3-32b": None,
    "qwen3-moe-30b": None,
    "qwen3-moe-235b": None
}

# Pricing configuration for local models (RMB per 1K tokens)
# Format: {"prompt": price_per_1k_tokens, "completion": price_per_1k_tokens}
LOCAL_MODEL_PRICING_RMB = {
    "qwen-2.5-72b": {"prompt": 0.004, "completion": 0.012},
    "qwen-2.5-32b": {"prompt": 0.002, "completion": 0.006},
    "qwen-2.5-14b": {"prompt": 0.001, "completion": 0.003},
    "qwen-2.5-7b": {"prompt": 0.0005, "completion": 0.001},
    "qwen-2.5-3b": {"prompt": 0.0003, "completion": 0.0009},
    "qwen-2.5-1.5b": {"prompt": 0, "completion": 0},
    "qwen-2.5-0.5b": {"prompt": 0, "completion": 0},
    "qwen3-4b": {"prompt": 0.0003, "completion": 0.0009},
    "qwen3-8b": {"prompt": 0.0005, "completion": 0.0012},
    "qwen3-14b": {"prompt": 0.001, "completion": 0.003},
    "qwen3-32b": {"prompt": 0.002, "completion": 0.006},
    "qwen3-moe-30b": {"prompt": 0.005, "completion": 0.001},
    "qwen3-moe-235b": {"prompt": 0.005, "completion": 0.001}
}

# Exchange rate: 1 RMB = 0.14 USD
RMB_TO_USD_EXCHANGE_RATE = 0.14

# VLLM server configuration
VLLM_API_BASE_AGENT = "http://localhost:8000/v1"  # Default vLLM OpenAI-compatible API endpoint
VLLM_API_BASE_USER = "http://localhost:8007/v1"  # Default vLLM OpenAI-compatible API endpoint
VLLM_TIMEOUT = 60  # Timeout in seconds for vLLM requests
