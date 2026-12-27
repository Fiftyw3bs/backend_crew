import os

from crewai import LLM

qwen38_27b = LLM(
    model="qwen3.8:27b-mlx",  # qwen3-coder:30b",
    base_url="http://localhost:11434/v1",
    api_key="ollama",
    temperature=0.7,
    timeout=1800,
    context_window_size=262144,
)

qwen3coder = LLM(
    model="qwen3-coder:30b",
    base_url="http://localhost:11434/v1",
    api_key="ollama",
    temperature=0.7,
    timeout=1800,
    context_window_size=262144,
)

deepseek = LLM(
    model="openrouter/deepseek/deepseek-v4-pro",
    base_url="https://openrouter.ai/api/v1",
    api_key=os.getenv("OPENROUTER_API_KEY"),  # Use your OpenRouter key here
    response_format={"type": "json_object"},  # forces JSON output
)

deepseekv4flash = LLM(
    model="openrouter/deepseek/deepseek-v4-flash-0731",
    base_url="https://openrouter.ai/api/v1",
    api_key=os.getenv("OPENROUTER_API_KEY"),  # Use your OpenRouter key here
    response_format={"type": "json_object"},  # forces JSON output
)

# deepseek = deepseekv4flash

function_calling_llm = LLM(
    model=os.getenv("TOOL_CALLING_OLLAMA_MODEL"),
    base_url="http://localhost:11434/v1",
    api_key="ollama",
)
