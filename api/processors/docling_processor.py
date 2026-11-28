"""
Every document is read by Docling (IBM, MIT licence) and cut by its
HybridChunker. Nothing in this file reads a PDF, a Word file or a table itself.

WHY (decided by Osas 2026-11-23)

Until this date ingestion was ~1,400 lines of our own: PyMuPDF and pymupdf4llm
with patched table rendering, a gate deciding which pages to send to a hosted
vision model, a cache of those paid reads, python-docx with a hand-built
Markdown table writer, and two hand-written chunkers. Each fix was measured and
each was real, but every one was a patch on a reader we owned. Docling does the
same jobs with trained models (layout, TableFormer for table structure, OCR),
runs offline at no per-page cost, and is maintained by people whose whole job
it is.

WHAT IS STILL OURS, AND WHY EACH PIECE IS

- The choice of options below. Each one is a Docling switch, not code.
- Tables are written into chunks as Markdown, not Docling's default
  "row, column = value" triplets: Markdown is what the answer agents and the
  reader already see, and every table measurement since 2026-08 was on it.
- The tokenizer is Qwen3-Embedding-0.6B's, because that is the model the chunk
  is embedded with. Counting with any other tokenizer makes the size limit a
  guess: a 400-token chunk by one count can be 300 or 500 by another.
- Chunks hang off the page they start on, because the page is the citation
  unit and retrieval joins every chunk to one page (see embed_and_store_pages).
- A page that is mostly figure is rendered to PNG and kept in GCS, so the
  reader can open the diagram itself (get_page_figure): a wiring diagram means
  what it means by where its lines go, and no text carries that.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import threading
from typing import Any, Dict, List, Optional

from docling.datamodel.base_models import DocumentStream, InputFormat
from docling.datamodel.pipeline_options import (
    PdfPipelineOptions,
    TableFormerMode,
    TesseractCliOcrOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.hierarchical_chunker import (
    ChunkingDocSerializer,
    ChunkingSerializerProvider,
)
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.transforms.serializer.markdown import MarkdownTableSerializer
from docling_core.types.doc import DoclingDocument, PictureItem
import pypdfium2  # Docling's own PDF dependency; used here only to count pages
from transformers import AutoTokenizer

from api.core.utils import store_document_bytes
from api.processors.base_processor import FileProcessor
from api.repositories.repository_manager import RepositoryManager

logger = logging.getLogger(__name__)

# The embedding model's own tokenizer, so a chunk's size is counted the way the
# embedder will count it. Same model as MODEL_EMBEDDING_ID in production.
TOKENIZER_ID = os.getenv("CHUNK_TOKENIZER_ID", "Qwen/Qwen3-Embedding-0.6B")

# 400 is what the old splitter targeted and every benchmark since 2026-08-30
# was measured at; changing it is a separate, measured decision.
CHUNK_TOKENS = int(os.getenv("CHUNK_TOKENS", "400"))

# No figure descriptions. Docling can run SmolVLM-256M on each picture, and
# measured 2026-11-23 on CPU five Trane pages took 1,244s and 3.5GB with it
# (still over 500s at batch 1, scale 1) against ~30s without; its weights
# were 3.3GB of the image. A figure contributes the words printed in it, and
# its image is kept for the reader.

# A PDF is converted PAGE_WINDOW pages at a time and the pieces joined with
# DoclingDocument.concatenate. Measured 2026-11-23 on the 71-page Trane manual:
# one conversion of the whole file grew ~50MB a page and was killed at 4GB
# (twice, with and without OCR or picture images). Ten-page windows held at
# 2.6GB; five-page windows with batch size 1 at 1.9GB, at the same ~6s a page.
PAGE_WINDOW = int(os.getenv("DOCLING_PAGE_WINDOW", "5"))


class _MarkdownTables(ChunkingSerializerProvider):
    def get_serializer(self, doc: DoclingDocument):
        return ChunkingDocSerializer(doc=doc, table_serializer=MarkdownTableSerializer())


def _converter() -> DocumentConverter:
    pdf = PdfPipelineOptions()
    pdf.do_ocr = True
    # The tesseract binary is already in the image; Docling's default OCR
    # engine would download a second set of models to do the same job.
    pdf.ocr_options = TesseractCliOcrOptions(lang=["eng"])
    pdf.do_table_structure = True
    # ACCURATE, Docling's default. FAST was tried 2026-11-23 to save memory and
    # scrambled the Trane error-code table and the Carrier charging chart (HVAC
    # Q5-8). ACCURATE reads both, but needs 2.7GB on Goodman GVXC p92, a wiring
    # diagram the layout model calls a table, so the worker gets 4GB.
    pdf.table_structure_options.mode = TableFormerMode.ACCURATE
    # Docling keeps no picture crops: every crop stays in memory until the
    # whole document is joined, and the 114-page Goodman GVXC manual (112
    # images) was OOM-killed at 3GB with them on (2026-11-23). Figure pages
    # are rendered one at a time afterwards instead (_figure_pages).
    pdf.generate_picture_images = False
    # One page in flight per stage: the memory measurement above. Larger
    # batches bought no speed on CPU.
    pdf.layout_batch_size = pdf.table_batch_size = pdf.ocr_batch_size = 1
    pdf.queue_max_size = 2
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.MD],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf)},
    )


# Loading the models takes seconds and a few hundred MB, so it happens once
# per process. The lock is because the worker can run two ingests at once and
# Docling's pipelines are not documented as safe to build concurrently.
_lock = threading.Lock()
_shared: Dict[str, Any] = {}


def _tools():
    with _lock:
        if not _shared:
            _shared["converter"] = _converter()
            tokenizer = HuggingFaceTokenizer(
                tokenizer=AutoTokenizer.from_pretrained(TOKENIZER_ID),
                max_tokens=CHUNK_TOKENS,
            )
            _shared["chunker"] = HybridChunker(
                tokenizer=tokenizer, serializer_provider=_MarkdownTables()
            )
        return _shared["converter"], _shared["chunker"]


def _first_page(chunk) -> Optional[int]:
    pages = [p.page_no for item in chunk.meta.doc_items for p in (item.prov or [])]
    return min(pages) if pages else None


# A page counts as a figure page when one picture covers this much of it. The
# same rule, and number, the old reader used to decide which pages were
# diagrams worth keeping as images (VISION_IMAGE_AREA, 2026-08-30).
FIGURE_AREA = float(os.getenv("FIGURE_AREA", "0.35"))
FIGURE_DPI = 150


def _figure_pages(doc: DoclingDocument, data: bytes) -> Dict[int, bytes]:
    """PNG of every page that is mostly one picture, rendered one at a time."""
    pages = set()
    for item, _ in doc.iterate_items():
        if not isinstance(item, PictureItem):
            continue
        for prov in item.prov or []:
            size = doc.pages.get(prov.page_no)
            if size and prov.bbox.area() >= FIGURE_AREA * size.size.width * size.size.height:
                pages.add(prov.page_no)
    if not pages:
        return {}
    out: Dict[int, bytes] = {}
    pdf = pypdfium2.PdfDocument(data)
    try:
        for n in sorted(pages):
            image = pdf[n - 1].render(scale=FIGURE_DPI / 72).to_pil()
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            out[n] = buf.getvalue()
    finally:
        pdf.close()
    return out


def read_document(data: bytes, filename: str) -> Dict[str, Any]:
    """Convert and chunk one file. Blocking; call it off the event loop.

    Returns {"units": [...], "pictures": {page: PNG bytes}, "paged": bool}.
    A unit is {page_num, text, page_text}, the shape embed_and_store_pages
    takes. A PDF's unit numbers are its pages. Word and Markdown have no pages
    until something renders them, so a section (a run of chunks under the same
    top heading) stands in, as it did before.
    """
    converter, chunker = _tools()
    name = filename
    # A .txt file is read as Markdown: plain text is valid Markdown, and
    # Docling has no plain-text reader of its own.
    if name.lower().endswith(".txt"):
        name = name[:-4] + ".md"
    if name.lower().endswith(".pdf"):
        pdf = pypdfium2.PdfDocument(data)
        total = len(pdf)
        pdf.close()
        doc = DoclingDocument.concatenate([
            converter.convert(
                DocumentStream(name=name, stream=io.BytesIO(data)),
                page_range=(start, min(start + PAGE_WINDOW - 1, total)),
            ).document
            for start in range(1, total + 1, PAGE_WINDOW)
        ])
    else:
        doc = converter.convert(DocumentStream(name=name, stream=io.BytesIO(data))).document

    chunks = list(chunker.chunk(doc))
    paged = any(_first_page(c) for c in chunks)

    units: List[Dict[str, Any]] = []
    section, last_heading = 0, object()
    for chunk in chunks:
        # contextualize() puts the chunk's heading path in front of its text,
        # which is Docling's intended input for an embedder: a row of a table
        # three pages into a section still says which section it is in.
        text = chunker.contextualize(chunk).strip()
        if not text:
            continue
        if paged:
            page = _first_page(chunk) or (units[-1]["page_num"] if units else 1)
        else:
            heading = (chunk.meta.headings or [None])[0]
            if heading != last_heading or section == 0:
                section, last_heading = section + 1, heading
            page = section
        units.append({"page_num": page, "text": text})

    pictures = _figure_pages(doc, data) if paged else {}

    # A figure page often starts no chunk: Goodman GSZC7 p7, the nomenclature
    # diagram, is a heading and two pictures, and HybridChunker folds a bare
    # heading into the next chunk. Without a unit of its own the page is never
    # stored, so it cannot be cited, read, or have its image opened.
    if paged:
        have = {u["page_num"] for u in units}
        for n in sorted(set(pictures) - have):
            text = doc.export_to_markdown(page_no=n).replace("<!-- image -->", "").strip()
            if text:
                units.append({"page_num": n, "text": text})

    # The page a reader opens from a citation, and the text read_page returns.
    if paged:
        page_text = {
            n: doc.export_to_markdown(page_no=n) for n in {u["page_num"] for u in units}
        }
    else:
        page_text = {}
        for u in units:
            page_text.setdefault(u["page_num"], []).append(u["text"])
        page_text = {n: "\n\n".join(t) for n, t in page_text.items()}
    for u in units:
        u["page_text"] = page_text[u["page_num"]]

    return {"units": units, "pictures": pictures, "paged": paged}


class DoclingProcessor(FileProcessor):
    """PDF, Word, Markdown and plain text, all through Docling."""

    def __init__(self, store: RepositoryManager):
        super().__init__()
        self.store = store

    async def process(self, file_data: bytes, file_id: int, user_id: int,
                      filename: str, **kwargs) -> Dict[str, Any]:
        # The same file_type values the old readers stored: pdf, docx, text.
        ext = os.path.splitext(filename)[1].lower().strip(".")
        file_type = ext if ext in ("pdf", "docx") else "text"
        logger.info(f"Reading {filename} (file {file_id}) with Docling")

        try:
            read = await asyncio.to_thread(read_document, file_data, filename)
        except Exception as e:
            self._log_error(f"Docling could not read {filename}", e)
            return self._failed(file_id, file_type, "This document could not be read")

        units = read["units"]
        if read["pictures"]:
            await self._store_figures(read["pictures"], int(file_id), units)

        try:
            await self.store.file_repo.update_file_status(int(file_id), "embedding")
        except Exception:
            logger.debug("Non-fatal: could not update status to 'embedding'")

        result = await self.embed_and_store_pages(
            units, file_id=int(file_id), user_id=user_id,
            filename=filename, file_type=file_type,
        )

        # A document that extracted nothing is a failure, not a success: left
        # "processed" it sits in the file list looking ready and answers
        # nothing. Counted across the whole document, so a resumed run that
        # finds everything already stored is finished, not empty.
        if result["stored_chunks"] == 0 and result["skipped_pages"] == 0:
            logger.error(f"No chunks extracted from {filename}; marking it failed")
            try:
                await self.store.file_repo.update_file_status(int(file_id), "failed")
            except Exception:
                logger.debug("Non-fatal: could not update status to 'failed'")
            return self._failed(file_id, file_type, "No content could be extracted from this document")

        return {
            "success": True,
            "file_id": file_id,
            "metadata": {
                "page_count": result["total_pages"],
                "chunk_count": result["stored_chunks"],
                "resumed_pages": result["skipped_pages"],
                "processor_type": "docling",
            },
        }

    async def _store_figures(self, pictures: Dict[int, bytes], file_id: int,
                             units: List[Dict[str, Any]]) -> None:
        """Keep each figure page's image beside its text, for the reader.

        Best effort: a figure that could not be stored must not fail the page.
        """
        record = await self.store.file_repo.get_file_by_id(file_id)
        workspace_id = (record or {}).get("workspace_id")
        if workspace_id is None:
            return
        urls: Dict[int, str] = {}
        for page, png in pictures.items():
            try:
                url = await store_document_bytes(
                    png, workspace_id, file_id, f"figure-p{page}.png"
                )
                if url:
                    urls[page] = url
            except Exception as e:
                logger.warning(f"Could not store the figure for page {page}: {type(e).__name__}")
        for u in units:
            if u["page_num"] in urls:
                u["flags"] = {"figure_url": urls[u["page_num"]]}

    @staticmethod
    def _failed(file_id, file_type: str, error: str) -> Dict[str, Any]:
        return {"success": False, "file_id": file_id, "error": error,
                "metadata": {"processor_type": "docling", "file_type": file_type}}
