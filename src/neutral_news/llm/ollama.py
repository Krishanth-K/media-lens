import json
import requests
from .base import LLMProvider
from neutral_news.extract.constants import ROLE_LABELS
from neutral_news.config import OLLAMA_BASE_URL, OLLAMA_MODEL

class OllamaProvider(LLMProvider):
    def __init__(self):
        self.base_url = OLLAMA_BASE_URL
        self.model = OLLAMA_MODEL

    def _generate(self, prompt: str, json_format: bool = False) -> str:
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_predict": 4096,
                "temperature": 0.0
            }
        }
        if json_format:
            payload["format"] = "json"

        response = requests.post(f"{self.base_url}/api/generate", json=payload)
        response.raise_for_status()
        return response.json().get("response", "")

    def extract_quotes(self, article_text: str) -> list[dict]:
        prompt = f"""You are an expert news analyst. Your task is to extract EVERY direct and indirect quote from the provided article.

Guidelines:
1. Scan the entire text. Do not stop after the first few quotes.
2. Look for direct quotes (inside " ") and indirect quotes (phrases like 'stated that...', 'according to...', 'claimed that...').
3. For every quote, identify the speaker and their role.
4. Role must be exactly one of: {ROLE_LABELS}, other.

Output Format:
Return a JSON object with a key "quotes" containing a list of all found quotes.
No explanation, no markdown, no code fences.

Example:
{{"quotes": [
    {{"quote_text": "The economy is growing", "speaker": "Minister X", "role": "government"}},
    {{"quote_text": "We disagree with the findings", "speaker": "Opposition Y", "role": "opposition"}}
]}}

Article:
{article_text}"""
        raw = self._generate(prompt, json_format=True)
        data = json.loads(raw.strip())

        # Ollama JSON mode often wraps lists in an object
        if isinstance(data, dict):
            quotes = data.get("quotes", [])
        else:
            quotes = data

        return quotes if isinstance(quotes, list) else []

    def generate_explanation(self, prompt: str) -> str:
        return self._generate(prompt).strip()
