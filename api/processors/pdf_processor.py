"""
PDF processor module - Handles extraction and processing of PDF documents.
"""
import logging
import re
from ..core.utils import (
    sanitize_extracted_text,
    upload_bytes_to_gcs,
    collapse_repeated_cells,
)
import os
import asyncio
import gc
from typing import Dict, List, Any, Optional, Tuple
from io import BytesIO
import json
from datetime import datetime

import pytesseract
from PIL import Image
import io
import fitz  # PyMuPDF
from api.repositories.repository_manager import RepositoryManager
from api.processors.base_processor import FileProcessor
from api.services.llm_service import (
    read_page,
    VISION_CONCURRENCY,
    VISION_DPI,
)
from api.core.utils import chunk_text
# The extractor. By the PyMuPDF authors and pinned to the same version, so it
# is the library already in this file rather than a second PDF stack.
import pymupdf4llm

# Two extraction paths ship in this library and the default is the wrong one for
# us. Measured 2026-08-30 over the same 147 real pages and the same reference
# data:
#
#                    rows intact   spaces kept inside cells   per page
#     layout (default)     78%              67%                0.94s
#     rag                  85%              76%                1.87s
#
# The layout path welds words together when it reassembles a cell: "released
# inplace of the WavyFin", "Replaced existingcopper coils". The raw text layer
# has those spaces, so it is the reassembly losing them, not the PDF. It costs
# retrieval directly, because the keyword arm of hybrid_search tokenises on
# words and "forperformance" matches nothing a person would type.
#
# Twice the time per page buys both. Ingestion is a background worker job where
# nobody is waiting, and this still replaces vision calls that cost ~146s a page.
# Accuracy is the product; speed here is not the binding constraint.
#
# use_layout() is the library's own switch, not a private flag, and it is global
# so it is set once here rather than per call.
pymupdf4llm.use_layout(False)

# A merged cell is written once, not once per column it spans. The rag path
# renders every table with PyMuPDF's Table.to_markdown(clean=False), whose
# fill_empty=True default "replaces None cells with the values above or left
# in an effort to approximate spans". Markdown cannot say "this cell spans
# three columns", so that copies it into all three. Measured 2026-10-16: the
# Trane mini split error-code pages (HVAC Q1-Q5) stored every code three times,
# 12% of that manual, and Trane p33 drops from 5,935 to 2,395 characters with
# the fill off. The cell is still there once, beside empty cells, which is what
# the page says. pymupdf4llm passes no fill_empty of its own, so the default is
# the switch; test_pdf_tables_are_not_filled.py fails if that ever changes.
import functools
from pymupdf.table import Table as _PdfTable

if not isinstance(_PdfTable.__dict__["to_markdown"], functools.partialmethod):
    _PdfTable.to_markdown = functools.partialmethod(_PdfTable.to_markdown, fill_empty=False)
logger = logging.getLogger(__name__)

class PDFProcessor(FileProcessor):
    """
    Processor for PDF documents.
    Handles text extraction and embedding generation.
    """
    
    def __init__(self, store: RepositoryManager):
        """
        Initialize the PDF processor.
        
        Args:
            store: RepositoryManager instance for database operations
        """
        super().__init__()
        self.store = store
        
    async def process(self, 
                     file_data: bytes, 
                     file_id: int, 
                     user_id: int, 
                     filename: str, 
                     **kwargs) -> Dict[str, Any]:
        """
        Process a PDF file: extract text, generate embeddings, create key concepts.
        
        Args:
            file_data: Raw PDF file data in bytes
            file_id: Database ID of the file
            user_id: ID of the user who owns the file
            filename: Name of the file
            **kwargs: Additional arguments
            
        Returns:
            Dictionary containing processing results
        """
        # Extract additional parameters
        language = kwargs.get('language', 'English')
        comprehension_level = kwargs.get('comprehension_level', 'Beginner')
        
        logger.info(f"Processing PDF file: {filename} (ID: {file_id}, User: {user_id}, Language: {language}, Level: {comprehension_level})")
        
        # Extract text from PDF with page numbers
        page_data = await self.extract_text_with_page_numbers(file_data, file_id=int(file_id))
        logger.info(f"PDF extraction complete. Pages: {len(page_data)}")

        if not page_data:
            logger.error(f"Failed to extract content from PDF: {filename}")
            return {
                "success": False,
                "file_id": file_id,
                "error": "Failed to extract content from PDF",
                "metadata": {
                    "processor_type": "pdf"
                }
            }
            
        # Process extracted pages and generate embeddings
        logger.info(f"Starting page processing and embedding generation for file {filename}")
        # Update status to 'embedding' to support REST polling progress
        try:
            await self.store.file_repo.update_file_status(int(file_id), "embedding")
        except Exception:
            logger.debug("Non-fatal: could not update status to 'embedding'")

        # Chunks are written batch by batch inside this call, so a crash keeps
        # the pages it already reached and the answer can already cite them.
        result = await self.embed_and_store_pages(
            page_data,
            file_id=int(file_id),
            user_id=user_id,
            filename=filename,
            file_type="pdf",
        )

        # A document that extracted nothing is a failure, not a success. Every
        # per-item exception is caught and logged so one bad page cannot lose a
        # whole document, which is right, but it meant a processor could catch
        # every page, produce zero chunks, and still mark the file processed.
        # The file then sits in the list looking ready and answers nothing, and
        # the only trace is a log line nobody reads.
        #
        # This exact shape shipped twice: once when the storage layer read a
        # structure no processor produced, and again on 2026-08-07 when
        # page_text was added referring to a variable that existed in one
        # processor and not another. Both were silent, and both are the reason
        # that loop now lives in one place.
        #
        # Counted across the whole document, not this attempt: a resumed run
        # that finds every page already stored does no work and is finished,
        # not empty.
        if result["stored_chunks"] == 0 and result["skipped_pages"] == 0:
            logger.error(
                f"No chunks extracted from {filename}; marking it failed rather "
                f"than leaving a document that looks ready and answers nothing"
            )
            try:
                await self.store.file_repo.update_file_status(int(file_id), "failed")
            except Exception:
                logger.debug("Non-fatal: could not update status to 'failed'")
            return {
                "success": False,
                "file_id": file_id,
                "error": "No content could be extracted from this document",
                "metadata": {"processor_type": "pdf"},
            }

        return {
            "success": True,
            "file_id": file_id,
            "metadata": {
                "page_count": len(page_data),
                "chunk_count": result["stored_chunks"],
                "resumed_pages": result["skipped_pages"],
                "processor_type": "pdf"
            }
        }
    
    # The vision model reads a page only when the page's words are not in the
    # file to be read.
    #
    # WHAT THIS USED TO BE, AND WHY IT WAS WRONG
    #
    # It used to route on how numeric a page was: 12% of characters being
    # digits sent the page to vision, on the reasoning that a table is mostly
    # numbers and prose is not. Measured 2026-08-30 across five real manuals,
    # 406 pages, that gate missed 147 of the 231 pages that contain a table:
    #
    #   goodman_gszc7   54 table pages,  44 never sent to vision
    #   goodman_gvxc    59 table pages,  55 never sent
    #   hch6            58 table pages,   4 never sent
    #   trane_dc        42 table pages,  26 never sent
    #   safe_care       18 table pages,  18 never sent
    #
    # The reason is structural, not a bad threshold. Digit ratio is a whole-page
    # average and losing a table is a local event. Page 7 of hch6 holds the
    # flash code table and scored 0.0377, three times under the threshold,
    # because the rest of the page is prose about defrost timers. There is no
    # value of this constant that finds that page without dragging in every
    # page of prose that happens to quote a temperature.
    #
    # The deeper error was what vision was being asked to do. get_text() throws
    # the layout away on line one; the gate then tried to guess whether that had
    # cost anything, and vision was paid to reconstruct it. Extraction is now
    # structural (see _structured_pages), so the layout is never discarded and
    # there is nothing to reconstruct.
    #
    # So vision is back to the only job it can do that nothing else can: pages
    # whose words are not in the file. A scan, and a figure whose labels are
    # drawn as vector art. Measured 2026-08-14, the goodman nomenclature diagram
    # is exactly that, and reading it gained four benchmark questions.
    VISION_IMAGE_AREA = float(os.getenv("VISION_IMAGE_AREA", "0.35"))

    def _page_is_unreadable_without_vision(self, page, text: str) -> bool:
        """Whether this page's content is absent from the file's text.

        Not "did we extract it badly", which is now the extractor's problem.
        This is "is it there at all".
        """
        if not text.strip():
            # A scan. Nothing to read but pixels.
            return True

        # A page drawn rather than written. The discriminator is the presence of
        # a table, because a ruled table is also hundreds of vector operations:
        # hch6's median page has 715 of them, so drawing count alone calls a
        # spec table a diagram. Where a table is detected the words are real
        # text in real cells, and the extractor can read them.
        try:
            if page.find_tables().tables:
                return False
        except Exception:
            logger.debug("Could not look for tables", exc_info=True)

        try:
            page_area = page.rect.width * page.rect.height
            image_area = 0.0
            for img in page.get_images(full=True):
                r = page.get_image_bbox(img)
                image_area += (r[2] - r[0]) * (r[3] - r[1])
            if page_area and image_area / page_area >= self.VISION_IMAGE_AREA:
                return True

            # Drawn rather than written, measured against how much this page
            # says. A raw drawing count cannot tell a wiring diagram from a
            # page of prose with ruled lines on it: measured 2026-08-31 over
            # 167 real pages, the old threshold of 60 sent 43 of them to
            # vision, and the ones just above it looked like this:
            #
            #     goodman_gszc7 p85    158 drawings   1,522 chars of text
            #     goodman_gvxc  p54     66 drawings   1,552 chars of text
            #
            # 1,500 characters is a full page of prose. At 146 seconds a page
            # that mistake cost about an hour per manual.
            #
            # Drawings per character separates the two cleanly, because a
            # figure draws a great deal and says almost nothing:
            #
            #      2.88   1,430 drawings    496 chars   last of the prose
            #     18.10   2,226 drawings    123 chars   first of the figures
            #
            # A 6x gap with nothing inside it. 5.0 sits in the middle of that
            # gap. The absolute floor is belt and braces: every page above the
            # gap has thousands of drawings, so it changes nothing here and
            # stops a nearly-blank page with a few lines on it from qualifying.
            #
            # This is the same question the rest of this function asks. If a
            # page's words are in the text layer, the extractor can read them
            # and vision has nothing to add; a page whose labels are vector art
            # has the drawings and not the words, which is exactly a high ratio.
            drawings = len(page.get_drawings())
            if (
                drawings >= self.VISION_VECTOR_DRAWINGS
                and drawings / max(len(text.strip()), 1) >= self.VISION_DRAWN_PER_CHAR
            ):
                return True
        except Exception:
            # A page whose geometry cannot be read is not worth failing
            # ingestion over; the extracted text still applies.
            logger.debug("Could not measure page geometry", exc_info=True)

        return False

    # Above this many vector drawing operations, a page's content is drawn
    # rather than written, so its text layer cannot account for what is on it.
    # Measured 2026-08-14: the goodman nomenclature diagram has 202, and pages
    # that are genuinely tables or prose have very few.
    # A floor, not the test. See _page_is_unreadable_without_vision: the test
    # is drawings per character, and this only stops a nearly-blank page from
    # reaching it on a handful of rules.
    VISION_VECTOR_DRAWINGS = int(os.getenv("VISION_VECTOR_DRAWINGS", "200"))
    VISION_DRAWN_PER_CHAR = float(os.getenv("VISION_DRAWN_PER_CHAR", "5.0"))

    def _text_layer_is_credible(self, page) -> bool:
        """Whether this page's text layer can arbitrate the vision output.

        True for tables and prose, where every character is present and only
        the order is wrong. False for figures, whose labels are drawn as vector
        art and never reach the text layer at all.
        """
        try:
            if len(page.get_drawings()) >= self.VISION_VECTOR_DRAWINGS:
                return False
            page_area = abs(page.rect.width * page.rect.height)
            if page_area:
                image_area = 0.0
                for img in page.get_images(full=True):
                    bbox = page.get_image_bbox(img)
                    if bbox:
                        image_area += abs(fitz.Rect(bbox).get_area())
                if image_area / page_area >= self.VISION_IMAGE_AREA:
                    return False
        except Exception:
            # If the page cannot be inspected, keep the stricter behaviour.
            return True
        return True

    @staticmethod
    def _structured_pages_blocking(pdf_data: bytes) -> Dict[int, str]:
        """The CPU half of _structured_pages. Runs on a worker thread.

        Opens its own Document from the bytes rather than borrowing the caller's.
        PyMuPDF objects are not for sharing across threads, and "nothing else
        touches this document during the await" is an invariant that holds today
        and would be nobody's job to preserve.
        """
        try:
            with fitz.open(stream=pdf_data, filetype="pdf") as doc:
                chunks = pymupdf4llm.to_markdown(doc, page_chunks=True)
                out: Dict[int, str] = {}
                for i, chunk in enumerate(chunks, 1):
                    try:
                        # Collapsed here rather than in the chunker, because
                        # this text is also what is stored as the page and what
                        # get_page hands back. Fixing it downstream would leave
                        # the duplication in everything a reader opens.
                        out[i] = collapse_repeated_cells(
                            sanitize_extracted_text(chunk.get("text") or "")
                        )
                    except Exception:
                        continue
                return out
        except Exception as e:
            logger.warning(
                f"Structural extraction failed ({type(e).__name__}), falling back "
                f"to the flat text layer for this document"
            )
            return {}

    async def _structured_pages(self, pdf_data: bytes) -> Dict[int, str]:
        """Every page as markdown, with its tables still tables.

        WHY THIS REPLACED page.get_text()

        get_text() returns one flat string. The PDF knows where its ruling
        lines and cell boundaries are, and that string is what is left after
        throwing them away, so a two-column table arrives as one run of codes
        followed by one run of meanings with nothing joining them.

        Measured 2026-08-30 on the 147 pages of five real manuals that hold a
        table, asking whether a row's first and last cell survive on one line:

            get_text()     4% of 912 rows
            pymupdf4llm   51% of 912 rows

        Same measurement, page 7 of hch6, the flash code table that started
        this: 0% to 93%. Code 73 is a shorted contactor and 74 is an open one,
        and before this those numbers and those meanings were in different
        paragraphs. Sending a technician to the wrong part on a live 230V
        circuit is the failure this prevents.

        Deterministic, local, and about 1.9s a page against roughly 146s for a
        vision call on the same page.

        OFF THE EVENT LOOP, WHICH IS NOT OPTIONAL

        This is synchronous CPU work and a long document is minutes of it. The
        worker renews its own job lease from an asyncio task on this loop
        (workers/worker.py, _hold_lease), and other tenants are queued behind
        this same slot. Called inline it blocks both: the heartbeat stops, and
        past the 15 minute lease the run is reclaimed as abandoned while it is
        still running. get_text() was milliseconds a page and hid this; at 1.9s
        a page it does not.

        Falls back to get_text() per document rather than raising. A document
        that ingests with poor structure is worth more than one that does not
        ingest, and the caller cannot tell the difference except in quality.
        """
        return await asyncio.to_thread(self._structured_pages_blocking, pdf_data)

    async def _store_figure(
        self, png: bytes, file_id: Optional[int], workspace_id: Optional[int], page_num: int
    ) -> Optional[str]:
        """Keep the picture of a figure page, not just the words read off it.

        WHY

        A figure page is read by the vision model, which turns a wiring diagram
        into a paragraph describing it. That paragraph is searchable and is the
        right thing for a model to read. It is the wrong thing for a technician
        to act on, because a diagram means what it means by where its lines go,
        and no transcription carries that.

        The image costs nothing extra to obtain: this page is already rendered
        to PNG to be sent to the vision model, and until now those bytes were
        handed to the model and dropped. Same bucket, same never-public rule,
        same signed-URL-per-request access as the document itself.

        Best effort. A figure that could not be stored must not fail the page:
        the transcription is still worth having.
        """
        if not png or file_id is None or workspace_id is None:
            return None
        try:
            return await upload_bytes_to_gcs(
                png, workspace_id, int(file_id), f"figure-p{page_num}.png"
            )
        except Exception as e:
            logger.warning(
                f"Could not store the figure for page {page_num}: {type(e).__name__}"
            )
            return None

    async def _read_page_with_vision(self, page, text_layer: str, png: bytes = b""):
        """Read a page with the vision model, and check its numbers.

        THE GUARDRAIL, AND THE PAGES IT MUST NOT BE APPLIED TO

        A vision model that invents a digit is the worst failure available
        here: a confident wrong refrigerant charge or torque value is a safety
        claim, not a typo. Measured 2026-08-12, a smaller model returned
        82/28/78 for a row that reads 82/28/80.

        So numbers are checked against the text layer. That rests on one
        assumption: the characters in the text layer are all CORRECT, and only
        their order is wrong. On a table that holds, which is what makes the
        layer a useful oracle and a useless transcription.

        ON A FIGURE IT IS FALSE, AND ENFORCING IT COST FOUR BENCHMARK QUESTIONS

        A leader-line nomenclature diagram draws its labels as vector art.
        Measured 2026-08-14 on page 7 of goodman_gszc7_service.pdf: 202 vector
        drawings, and the vision model read it correctly at 3,462 characters,
        including the two values the benchmark asks for. Sixteen of its numbers
        were absent from the text layer, so the whole page was rejected:

            '21'  (cabinet width, question 14)   in text layer: FALSE
            '410' (refrigerant,   question 15)   in text layer: FALSE

        Those numbers are not on the text layer to be verified against. The
        page was discarded and its garbled text kept, which is how question 13
        came to answer 1200 where the diagram says 1600. The check was
        rejecting precisely the pages vision exists for.

        So the hard reject applies only where its assumption holds: a page whose
        text layer is a credible record of what is on it. On a figure-dominant
        page the output is kept and flagged instead, because an unverifiable
        transcription still beats character soup that produces confident wrong
        answers.

        What this catches: a number that appears nowhere on a text-bearing page.
        What it cannot catch: a number that exists on the page and has been put
        in the wrong cell. That is why the model is chosen for accuracy first
        and this is a second line rather than a licence to use a cheap one.

        Returns (markdown, flags). Empty markdown means fall back.
        """
        try:
            # Rendered by the caller when it also stored the figure, so a page
            # is rasterised once rather than once per purpose.
            if not png:
                png = page.get_pixmap(dpi=VISION_DPI).tobytes("png")
            markdown = await read_page(png, hint=text_layer)
        except Exception as e:
            logger.warning(f"Could not render page for vision: {type(e).__name__}")
            return "", {}

        if not markdown:
            return "", {}

        source_numbers = set(re.findall(r"\d+(?:\.\d+)?", text_layer or ""))
        invented = [
            n for n in re.findall(r"\d+(?:\.\d+)?", markdown)
            if n not in source_numbers
        ]
        # A handful of stray numbers are ordinary: a markdown table adds none,
        # but a model may spell out a figure caption or renumber a list. Many
        # of them means it is writing rather than reading.
        if len(set(invented)) > 5:
            if self._text_layer_is_credible(page):
                logger.warning(
                    f"Vision output introduced {len(set(invented))} numbers absent "
                    f"from the text layer; keeping the text layer for this page"
                )
                return "", {"vision_rejected": "introduced numbers not on the page"}
            # A figure page's text layer is incomplete, not merely disordered,
            # so it cannot arbitrate. Keep the read and say it is unverified.
            logger.info(
                f"Vision output introduced {len(set(invented))} numbers absent from "
                f"the text layer, but this page is figure-dominant so the layer "
                f"cannot verify it; keeping the read and flagging it"
            )
            return markdown, {
                "vision_unverified_page": "figure page; text layer cannot verify",
                "vision_unverified_numbers": sorted(set(invented))[:10],
            }

        flags = {}
        if invented:
            # Kept rather than discarded, and recorded. Somebody reading a
            # citation deserves to know the page was transcribed rather than
            # read directly.
            flags["vision_unverified_numbers"] = sorted(set(invented))[:10]
        return markdown, flags

    async def extract_text_with_page_numbers(
        self, pdf_data: bytes, file_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Extracts text from PDF data while capturing page numbers.
        Falls back to OCR (Tesseract) if a page contains only images.

        Pages read by the vision model are cached in `page_reads` as each one
        lands, and a re-run picks them back up. Without that, an ingest
        interrupted at page 57 of 58 re-bought all 57, at about three minutes
        each. Pass `file_id` to get the cache; omit it and this behaves exactly
        as it did before, which is what the non-ingest callers want.

        Args:
            pdf_data: PDF file data in bytes
            file_id: the file these pages belong to, if they are being ingested

        Returns:
            List of dictionaries with page numbers and text content
        """
        page_texts = []
        page_flags: Dict[int, Any] = {}
        # Pages whose text is markdown with structure worth respecting, from
        # either source. The chunker needs to know, because it cuts markdown on
        # row boundaries and a flat text layer only has pipes that are not
        # tables. Two sets rather than one: `vision_pages` also decides what is
        # worth caching in `page_reads`, since only vision output was paid for.
        markdown_pages: set = set()
        vision_pages: set = set()
        read_by_vision = 0
        resumed = 0

        cached: Dict[int, Dict[str, Any]] = {}
        if file_id is not None:
            try:
                cached = await self.store.file_repo.cached_page_reads(int(file_id))
            except Exception as e:
                logger.warning(f"Could not read cached pages for file {file_id}: {e}")

        async def remember(n: int, text_value: str, source: str, flags: Optional[Dict] = None):
            if file_id is None:
                return
            await self.store.file_repo.save_page_read(
                int(file_id), n, text_value, source, flags
            )

        try:
            with fitz.open(stream=pdf_data, filetype="pdf") as doc:
                # Structure first, for the whole document at once. Whatever
                # comes back is markdown and keeps its tables; anything this
                # misses falls back to the flat layer per page below.
                structured = await self._structured_pages(pdf_data)

                layer = {}
                needs_vision = []
                for page_num, page in enumerate(doc, 1):
                    flat = sanitize_extracted_text(page.get_text("text"))
                    text = structured.get(page_num) or flat
                    layer[page_num] = text
                    # Tables survived extraction, so the markdown chunker is the
                    # right one. It cuts on row boundaries and repeats the
                    # header, where the general splitter counts to 400 tokens
                    # and lands mid-row.
                    if structured.get(page_num):
                        markdown_pages.add(page_num)
                    hit = cached.get(page_num)
                    if hit and hit.get("source") == "vision":
                        # Already paid for. Its flags come back with it, so a
                        # resumed page is no more trusted than a fresh one.
                        layer[page_num] = hit["text"]
                        vision_pages.add(page_num)
                        markdown_pages.add(page_num)
                        if hit.get("flags"):
                            page_flags[page_num] = hit["flags"]
                        resumed += 1
                        continue
                    # `flat`, not the structured text: the question is whether
                    # the words are in the file at all, and a scanned page has
                    # an empty text layer no matter how well it is parsed.
                    if self._page_is_unreadable_without_vision(page, flat):
                        needs_vision.append(page_num)

                if resumed:
                    logger.info(f"Resumed {resumed} page(s) already read by the vision model")

                # Where a stored figure goes. Looked up once and only when there
                # is a figure to store, so nothing changes for a document that
                # is all text.
                workspace_id = None
                if needs_vision and file_id is not None:
                    try:
                        record = await self.store.file_repo.get_file_by_id(int(file_id))
                        workspace_id = (record or {}).get("workspace_id")
                    except Exception:
                        logger.debug("Could not resolve workspace for figures", exc_info=True)

                # Concurrently, because a page takes about 146 seconds and
                # doing 112 of them one after another is four and a half hours
                # for one corpus. The cap exists because the far end is a
                # shared inference endpoint and this runs inside a worker slot
                # that other tenants are queued behind.
                if needs_vision:
                    logger.info(
                        f"Reading {len(needs_vision)} of {doc.page_count} pages with "
                        f"the vision model, {VISION_CONCURRENCY} at a time"
                    )
                    gate = asyncio.Semaphore(VISION_CONCURRENCY)

                    async def read_one(n: int):
                        async with gate:
                            page_obj = doc[n - 1]
                            png = b""
                            try:
                                png = page_obj.get_pixmap(dpi=VISION_DPI).tobytes("png")
                            except Exception:
                                logger.debug("Could not rasterise page", exc_info=True)
                            figure_url = await self._store_figure(
                                png, file_id, workspace_id, n
                            )
                            markdown, flags = await self._read_page_with_vision(
                                page_obj, layer[n], png=png
                            )
                            if figure_url:
                                # On the page's flags, which already reach the
                                # segment's meta_data and come back with every
                                # search result. A citation can then show the
                                # figure rather than only describe it.
                                flags = {**(flags or {}), "figure_url": figure_url}
                        # Saved here rather than after the gather, because the
                        # gather is the hour that keeps getting interrupted.
                        if markdown:
                            await remember(n, markdown, "vision", flags)
                        return n, (markdown, flags)

                    # return_exceptions, because a bare gather aborts on the
                    # first failure: it returns the moment one page raises,
                    # while its siblings are still mid-call. Every page already
                    # read but not yet saved was lost with it, and the whole
                    # document then fell into the handler below and extracted
                    # nothing. One page that the vision endpoint refused should
                    # cost that page its markdown and nothing else, because the
                    # text layer for it is still right there.
                    failed = 0
                    for outcome in await asyncio.gather(
                        *(read_one(n) for n in needs_vision), return_exceptions=True
                    ):
                        if isinstance(outcome, BaseException):
                            failed += 1
                            logger.warning(f"A page could not be read by vision: {outcome}")
                            continue
                        n, (markdown, flags) = outcome
                        if markdown:
                            layer[n] = markdown
                            vision_pages.add(n)
                            markdown_pages.add(n)
                            read_by_vision += 1
                            if flags:
                                page_flags[n] = flags
                    if failed:
                        logger.warning(
                            f"{failed} of {len(needs_vision)} pages fell back to the "
                            f"text layer because the vision call failed"
                        )

                for page_num in range(1, doc.page_count + 1):
                    text = layer[page_num]
                    if not text.strip():
                        hit = cached.get(page_num)
                        if hit and hit.get("source") == "ocr":
                            text = hit["text"]
                        else:
                            # Nothing from the text layer and nothing from
                            # vision. OCR is the last resort it always was.
                            pix = doc[page_num - 1].get_pixmap(dpi=300)
                            image = Image.open(io.BytesIO(pix.tobytes("png")))
                            text = pytesseract.image_to_string(image)
                            logger.debug(f"OCR extracted: {len(text)} chars")
                            await remember(page_num, text, "ocr")

                    page = {
                        "page_num": page_num,
                        "text": f"Page {page_num}\n{text.strip()}",  # Use 'text' for consistency
                        # Tells the chunker this page has structure worth
                        # respecting, so it cuts on row boundaries and repeats
                        # the header rather than counting to 400 tokens and
                        # landing mid-row. True for structural extraction and
                        # for vision, false only where both failed and the flat
                        # text layer is standing in: running the markdown
                        # chunker over character soup finds pipes that are not
                        # tables.
                        "is_markdown": page_num in markdown_pages,
                    }
                    # How this page was read, when there is anything to say
                    # about it. A figure page kept despite carrying numbers the
                    # text layer could not confirm is the case this exists for:
                    # somebody following that citation deserves to know the page
                    # was transcribed rather than read directly.
                    #
                    # Collected and dropped on the floor until 2026-08-15. The
                    # flags reached `page_reads`, which is an extraction cache
                    # nothing queries at answer time, and went no further, so
                    # the deliberate decision to keep an unverified page and say
                    # so said nothing to anybody. On the page they reach the
                    # segment's meta_data, which hybrid_search already returns
                    # with every result.
                    if page_flags.get(page_num):
                        page["flags"] = page_flags[page_num]
                    page_texts.append(page)

            logger.info(
                f"Extracted {len(page_texts)} pages, {read_by_vision} of them read "
                f"by the vision model, {resumed} resumed from a previous attempt"
            )
            return page_texts
        except Exception as e:
            logger.error(f"Error extracting text (Tesseract fallback): {e}", exc_info=True)
            return []
    
    async def extract_content(self, **kwargs) -> Dict[str, Any]:
        """
        Extract raw content from the PDF file.
        
        Args:
            **kwargs: Must include 'file_data' as bytes
            
        Returns:
            Dict containing extracted page content
        """
        file_data = kwargs.get('file_data')
        if not file_data:
            raise ValueError("Missing required 'file_data' parameter")
            
        page_data = self.extract_text_with_page_numbers(file_data)
        return {"pages": page_data}
    
    async def generate_embeddings(self, content: Dict[str, Any]) -> Dict[str, Any]:
        """
        Generate embeddings for the extracted PDF content.
        
        Args:
            content: Dictionary containing pages with extracted content
            
        Returns:
            Dict containing content with embeddings
        """
        pages = content.get("pages", [])
        processed_data = await self.process_pages(pages)
        return processed_data
    
    def _log_error(self, message: str, error: Exception) -> None:
        """Log an error with consistent format."""
        logging.error(f"{message}: {str(error)[:200]}", exc_info=True)
