"""Turn a file into text the engine can ingest, plus an honest account of what was read.

Public surface only. Format modules are private — add a format by registering it in
`registry.py`, never by importing its module directly from outside this package."""
from .base import (Child, ExtractedDoc, ExtractorUnavailable, NotReadable, Section,
                   normalize_text)
from .registry import extractor_status, from_bytes, from_file, supported_extensions

__all__ = ["Child", "NotReadable", "ExtractedDoc", "ExtractorUnavailable", "Section",
           "normalize_text", "extractor_status", "from_bytes", "from_file", "supported_extensions"]
