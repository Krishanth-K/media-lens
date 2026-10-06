from neutral_news.config import LLM_PROVIDER

_instances = {}

def get_llm(provider_name: str = None):
    """
    Factory function to get the appropriate LLM provider.
    
    Args:
        provider_name: Optional. If not provided, falls back to the globally configured LLM_PROVIDER.
                       Valid options: 'gemini', 'ollama'.
    """

    if provider_name is None:
        provider_name = LLM_PROVIDER

    if provider_name not in _instances:
        if provider_name == "ollama":
            from .ollama import OllamaProvider
            _instances["ollama"] = OllamaProvider()
        else:
            from .gemini import GeminiProvider
            _instances["gemini"] = GeminiProvider()
            
    return _instances[provider_name]
