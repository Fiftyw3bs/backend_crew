import os

from crewai_tools import RagTool
from crewai_tools.tools.rag import RagToolConfig, VectorDbConfig, ProviderSpec

embedding_model: ProviderSpec = {
    "provider": "ollama",
    "config": {
        "model_name": "mxbai-embed-large:335m",
        "url": "http://localhost:11434/api/embeddings"
    }
}

rag_config: RagToolConfig = {
    "embedding_model": embedding_model
}

# Create a RAG tool with default settings
rag_tool = RagTool(config=rag_config, summarize=True)

# Add content from a file
# rag_tool.add(data_type="directory", path=os.getenv("PATH_TO_SPEC"))
# rag_tool.add(data_type="file", path=os.getenv("PATH_TO_KNOWLEDGE_FILE"))
# rag_tool.add(data_type="file", path=os.getenv("PATH_TO_IGBESE_SWAGGER_FILE"))
# rag_tool.add(data_type="file", path=os.getenv("PATH_TO_ARCH_FILE"))

# Add content from a web page
# rag_tool.add(data_type="website", url="https://sessionjs.github.io/docs/sogs/")
# rag_tool.add(data_type="github", path=os.getenv("https://github.com/aiken-lang/merkle-patricia-forestry"))
# rag_tool.add(data_type="github", path=os.getenv("https://github.com/orbitdb/orbitdb"))