"""
Factory for selecting the appropriate file processor.
"""
import os
import logging
from typing import Optional, Dict, Any, Type

# Use absolute imports instead of relative imports
from api.ingestion.base_processor import FileProcessor
from api.ingestion.docling_processor import DoclingProcessor, IMAGE_EXTENSIONS
from api.ingestion.spreadsheet import SpreadsheetProcessor
from api.ingestion.media import MediaProcessor, MEDIA_EXTENSIONS

DOCUMENT_EXTENSIONS = ("pdf", "docx", "pptx", "md", "txt", "html", "htm", "eml")
SPREADSHEET_EXTENSIONS = ("xlsx", "csv")
# api/ingestion/__init__.py repeats this list; test_spreadsheet checks they agree.
SUPPORTED_EXTENSIONS = DOCUMENT_EXTENSIONS + IMAGE_EXTENSIONS + SPREADSHEET_EXTENSIONS + MEDIA_EXTENSIONS
from api.repositories.repository_manager import RepositoryManager

logger = logging.getLogger(__name__)

class FileProcessingFactory:
    """
    Factory class that determines and returns the appropriate file processor based on file type.
    """
    
    def __init__(self, store: RepositoryManager):
        """
        Initialize the factory.
        
        Args:
            store: Repository manager instance for database operations
        """
        self.store = store
        
    def get_processor(self, filename: str) -> Optional[FileProcessor]:
        """
        Get the appropriate processor for the file.
        
        Args:
            filename: Name or URL of the file to process
            
        Returns:
            An instance of the appropriate FileProcessor subclass, or None if no suitable processor found
        """
        # Handle files by extension
        try:
            _, ext = os.path.splitext(filename)
            ext = ext.lower().strip('.')
            logger.debug(f"Detected file extension: .{ext} for file: {filename}")
        except Exception as e:
            logger.error(f"Error extracting extension from filename '{filename}': {e}")
            return None
        
        # Documents through Docling (docling_processor.py), tables through
        # spreadsheet.py, recordings through media.py. Anything else has no reader and is refused at upload.
        processor_map = {ext: DoclingProcessor for ext in DOCUMENT_EXTENSIONS + IMAGE_EXTENSIONS}
        processor_map.update({ext: SpreadsheetProcessor for ext in SPREADSHEET_EXTENSIONS})
        processor_map.update({ext: MediaProcessor for ext in MEDIA_EXTENSIONS})

        processor_class = processor_map.get(ext)
        
        if processor_class:
            try:
                logger.info(f"Selected {processor_class.__name__} for file: {filename} with extension .{ext}")
                return processor_class(self.store)
            except Exception as e:
                logger.error(f"Error instantiating {processor_class.__name__} for file '{filename}': {e}")
                return None
        else:
            logger.warning(f"No suitable processor found for file: {filename} with extension .{ext}")
            return None
