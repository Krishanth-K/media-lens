import os
from dotenv import load_dotenv
load_dotenv(override=True)

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/neutral_news"
)

GEMINI_API_KEY_POOL = os.getenv("GEMINI_API_KEY", "").split(',')

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").lower()
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen-2.5:7b-instruct")
