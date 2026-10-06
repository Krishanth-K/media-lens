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
            "stream": False
        }
        if json_format:
            payload["format"] = "json"

        response = requests.post(f"{self.base_url}/api/generate", json=payload)
        response.raise_for_status()
        return response.json().get("response", "")

    def extract_quotes(self, article_text: str) -> list[dict]:
        prompt = f"""Extract all direct and indirect quotes from the news article below.
For each quote, identify the speaker's name and their role.

Role must be exactly one of: {ROLE_LABELS}, other

Return ONLY a JSON array. No explanation, no markdown, no code fences.
Example: [{{"quote_text": "We will act soon", "speaker": "Amit Shah", "role": "government"}}]

Article:
{article_text}"""
        try:
            raw = self._generate(prompt, json_format=True)
            quotes = json.loads(raw.strip())
            return quotes if isinstance(quotes, list) else []
        except Exception as e:
            print(f"Ollama extraction failed: {e}")
            return []

    def generate_explanation(self, prompt: str) -> str:
        try:
            return self._generate(prompt).strip()
        except Exception as e:
            print(f"Ollama explanation failed: {e}")
            return ""
