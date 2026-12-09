

from crewai import Memory

embedder={"provider": "ollama", "config": {
        "model_name": "mxbai-embed-large:335m"}}

custom_memory = Memory(
    storage=embedder,  # Replace with actual storage implementation
    recency_weight=0.5,
    recency_half_life_days=7,
    embedder=embedder,
)
