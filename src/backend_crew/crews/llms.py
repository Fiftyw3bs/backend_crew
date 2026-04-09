

import os

from crewai import LLM

deepseek = LLM(
            model="deepseek/deepseek-coder",
            base_url="https://api.deepseek.com/v1",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            temperature=0.7,
            timeout=100,
        )