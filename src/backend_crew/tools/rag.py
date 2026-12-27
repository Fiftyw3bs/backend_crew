from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from typing import Any

from crewai.rag.embeddings.factory import build_embedder
from crewai.rag.qdrant.config import QdrantConfig
from crewai.rag.qdrant.embedding_adapter import QdrantEmbeddingAdapter
from crewai_tools import RagTool
from crewai_tools.adapters.crewai_rag_adapter import CrewAIRagAdapter
from crewai_tools.rag.data_types import DataType
from crewai_tools.rag.misc import sanitize_metadata_for_chromadb
from crewai_tools.tools.rag import ProviderSpec, RagToolConfig


class OCRRagAdapter(CrewAIRagAdapter):
    """CrewAI RAG adapter with per-page OCR fallback for PDFs."""

    ocr_lang: str = "eng"
    ocr_dpi: int = 300

    # OCR if the text layer has fewer than this many characters.
    min_text_chars: int = 20

    # Also OCR image-containing pages whose text layer is short.
    ocr_image_pages: bool = True
    min_text_chars_with_images: int = 200

    # OCR every page, even when a text layer exists.
    force_ocr: bool = False

    def add(self, *args: Any, **kwargs: Any) -> None:
        items: list[Any] = list(args)
        for key in ("path", "file_path"):
            if kwargs.get(key) is not None:
                items.append(kwargs[key])

        pdf_items: list[Any] = []
        other_items: list[Any] = []

        for item in items:
            if self._is_pdf(item, kwargs.get("data_type")):
                pdf_items.append(item)
            else:
                other_items.append(item)

        if not pdf_items:
            super().add(*args, **kwargs)
            return

        if other_items:
            raise ValueError("Add PDF content separately from non-PDF content.")

        base_metadata = dict(kwargs.get("metadata") or {})

        for item in pdf_items:
            source = self._source_of(item)
            item_metadata = item.get("metadata", {}) if isinstance(item, dict) else {}

            content, pdf_metadata = self._extract_pdf(source)
            metadata = {**base_metadata, **item_metadata, **pdf_metadata}
            self._add_text(content, metadata)

    @staticmethod
    def _source_of(item: Any) -> str:
        if isinstance(item, dict):
            return str(item.get("source") or item.get("content") or "")
        return str(item)

    @staticmethod
    def _is_pdf(item: Any, data_type: Any) -> bool:
        if data_type in (DataType.PDF_FILE, "pdf_file"):
            return True

        source = OCRRagAdapter._source_of(item).lower().split("?")[0]
        return source.endswith(".pdf")

    def _extract_pdf(self, source: str) -> tuple[str, dict[str, Any]]:
        import pymupdf

        doc = pymupdf.open(source)
        page_count = len(doc)
        page_texts: list[str] = []
        ocr_pages: list[int] = []

        try:
            for page_no, page in enumerate(doc, start=1):
                text = page.get_text("text").strip()
                image_count = len(page.get_images(full=True))

                needs_ocr = self.force_ocr or len(text) < self.min_text_chars

                if (
                    self.ocr_image_pages
                    and image_count
                    and len(text) < self.min_text_chars_with_images
                ):
                    needs_ocr = True

                if needs_ocr:
                    ocr_text = self._ocr_page(page)
                    if len(ocr_text) > len(text):
                        text = ocr_text
                        ocr_pages.append(page_no)

                if text:
                    page_texts.append(f"Page {page_no}:\n{text}")
        finally:
            doc.close()

        content = "\n\n".join(page_texts)
        if not content:
            content = f"[No extractable text even after OCR: {Path(source).name}]"

        metadata = {
            "source": source,
            "file_name": Path(source).name,
            "file_type": "pdf",
            "num_pages": page_count,
            "ocr_pages": ocr_pages,
            "ocr_applied": bool(ocr_pages),
            "ocr_engine": "pytesseract",
            "ocr_lang": self.ocr_lang,
        }
        return content, metadata

    def _ocr_page(self, page: Any) -> str:
        from PIL import Image
        import pytesseract

        pix = page.get_pixmap(dpi=self.ocr_dpi, alpha=False)
        image = Image.frombytes(
            "RGB",
            (pix.width, pix.height),
            pix.samples,
        )
        return pytesseract.image_to_string(
            image,
            lang=self.ocr_lang,
        ).strip()

    def _add_text(self, content: str, metadata: dict[str, Any]) -> None:
        if self._client is None:
            raise RuntimeError("RAG client is not initialized")

        chunks = DataType.TEXT_FILE.get_chunker().chunk(content)
        documents: list[dict[str, Any]] = []

        for index, chunk in enumerate(chunks):
            chunk_metadata = {
                **metadata,
                "data_type": DataType.TEXT.value,
                "chunk_index": index,
                "total_chunks": len(chunks),
            }

            chunk_hash = hashlib.sha256(
                f"{metadata.get('source', '')}:{index}:{chunk}".encode()
            ).hexdigest()

            documents.append(
                {
                    "doc_id": str(uuid.UUID(chunk_hash[:32])),
                    "content": chunk,
                    "metadata": sanitize_metadata_for_chromadb(chunk_metadata),
                }
            )

        self._client.add_documents(
            collection_name=self.collection_name,
            documents=documents,
            batch_size=50,
        )


def get_absolute_paths(directory):
    """Return absolute paths of all files under directory."""
    return [
        os.path.abspath(os.path.join(dirpath, f))
        for dirpath, _, filenames in os.walk(directory)
        for f in filenames
    ]


# Or with pathlib (Python 3.5+):
def get_absolute_paths_pathlib(directory):
    return [str(f.resolve()) for f in Path(directory).rglob("*.pdf") if f.is_file()]


embedding_model: ProviderSpec = {
    "provider": "ollama",
    "config": {
        "model_name": "mxbai-embed-large:335m",
        "url": "http://localhost:11434/api/embeddings",
    },
}

rag_config: RagToolConfig = {"embedding_model": embedding_model}

# 1. Build the CrewAI embedder from your ProviderSpec
embedder = build_embedder(embedding_model)

# 2. Adapt it for Qdrant
qdrant_embedding = QdrantEmbeddingAdapter(embedder)

# 3. Create the provider config the adapter expects
provider_config = QdrantConfig(
    embedding_function=qdrant_embedding,
    # optionally: collection_name="ocr_pdf_docs" or other Qdrant options
)

adapter = OCRRagAdapter(
    collection_name="ocr_pdf_docs",
    ocr_lang="eng",
    ocr_dpi=300,
    force_ocr=False,
    config=provider_config,
)

# Create a RAG tool with default settings
rag_tool = RagTool(config=rag_config, summarize=True)

# Add content from a file
# rag_tool.add(data_type="file", path=os.getenv("PATH_TO_IGBESE_SWAGGER_FILE"))
# rag_tool.add(data_type="file", path=os.getenv("PATH_TO_ARCH_FILE"))

# Add content from a web page
# rag_tool.add(data_type="website", url="https://sessionjs.github.io/docs/sogs/")
# rag_tool.add(data_type="github", path=os.getenv("https://github.com/aiken-lang/merkle-patricia-forestry"))
# rag_tool.add(data_type="github", path=os.getenv("https://github.com/orbitdb/orbitdb"))
# rag_tool.add(data_type="directory", path=os.getenv("PATH_TO_SPEC"))

cbn_files = get_absolute_paths_pathlib("/Users/pfhem/Documents/CBN")

cbn_rag_tool = RagTool(
    adapter=adapter,
    collection_name="ocr_pdf_docs",
    summarize=True,
)

def mk_rag_tool(files: list[str]) -> RagTool: 
    tool = RagTool(
        adapter=adapter,
        collection_name="ocr_pdf_docs",
        summarize=True,
    )
    for file in files:
        tool.add(data_type="file", path=file)
    return tool

# for file in cbn_files:
#     cbn_rag_tool.add(data_type="file", path=file)
