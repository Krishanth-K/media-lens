from abc import ABC, abstractmethod


class LLMProvider(ABC):
    @abstractmethod
    def generate_explanation(self, prompt: str) -> str:
        """Call LLM to generate a neutral, factual narrative from analysis evidence.

        Used by the Phase 6 explainability layer. The prompt is pre-built by
        explain/prompt.py and contains only structured, pre-computed facts —
        the model is instructed to narrate, not analyse.

        Args:
            prompt: The full structured prompt from explain/prompt.py.

        Returns:
            The generated explanation text (stripped). Returns an empty string
            if the API call fails or returns nothing.

        Raises:
            Exception: Propagates API errors so the caller can handle retries/logging.
        """


    @abstractmethod
    def extract_quotes(self, article_text: str) -> list[dict]:
        """Call Gemini Flash to extract quotes from a news article.

        Returns a list of dicts: [{"quote_text": ..., "speaker": ..., "role": ...}]

        Roles are exactly one of:
             other
        Returns an empty list if the article has no quotes or parsing fails.
        """
