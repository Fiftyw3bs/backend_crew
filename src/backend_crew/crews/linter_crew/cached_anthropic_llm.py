import os
import anthropic
from typing import List, Dict, Any, Optional

class CachedAnthropicLLM:
    """
    A custom LLM that uses the Anthropic Messages API with prompt caching.
    It expects a system prompt and automatically appends a long text block
    to exceed the 1024-token threshold required for caching.
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        system_prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        cache_ttl: str = "ephemeral",  # only 'ephemeral' is currently supported
    ):
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

        # Headers required for prompt caching (beta)
        headers = {
            "anthropic-version": "2023-06-01",
            "anthropic-beta": "prompt-caching-2024-07-31",
        }

        self.client = anthropic.Anthropic(api_key=api_key, default_headers=headers)

        # Build the system prompt blocks.
        # The last block gets cache_control and contains a long text.
        long_text = self._build_long_text(system_prompt)
        self.system_blocks = [
            {"type": "text", "text": "You are an expert TypeScript analyzer."},
            {"type": "text", "text": "Follow the user's instructions carefully."},
            {"type": "text", "text": long_text, "cache_control": {"type": cache_ttl}},
        ]

    def _build_long_text(self, base_prompt: str) -> str:
        """Ensure the final block is long enough (>1024 tokens) by repeating the base prompt."""
        # Rough estimate: 1 token ≈ 4 characters in English.
        # We want at least 1024 tokens → ~4096 characters.
        repeat_count = max(1, 4096 // len(base_prompt) + 1)
        return (base_prompt + "\n") * repeat_count

    def __call__(self, messages: List[Dict[str, str]], **kwargs) -> Any:
        """
        Call the Anthropic API with the cached system blocks.
        Returns a simple object with a 'content' attribute (the assistant's reply).
        CrewAI expects the LLM to return something that has a .content attribute
        containing the text.
        """
        # Merge kwargs with instance defaults
        max_tokens = kwargs.get("max_tokens", self.max_tokens)
        temperature = kwargs.get("temperature", self.temperature)

        response = self.client.messages.create(
            model=self.model,
            system=self.system_blocks,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )

        # Return an object that mimics CrewAI's LLM response.
        # CrewAI likely expects a string or an object with a .content attribute.
        # We'll create a simple container.
        class Response:
            def __init__(self, text):
                self.content = text

        return Response(response.content[0].text)