"""One process-wide lock around every use of PDFium (pypdfium2).

WHY. PDFium is not thread-safe: pypdfium2's own documentation says it must not be called from
several threads at once. The REST engine serves requests from a thread pool, and the app imports a
folder with 4 uploads in flight, so two PDFs used to be parsed at the same time. Measured on a real
folder (2026-10-01): concurrent parsing raised "Failed to load document (Data format error)" and
"Failed to load page" (which the app showed as "internal error"), left threads spinning inside
libpdfium so a whole import stalled at "Reading…", and once SIGSEGV'd the engine
(CPDF_Color::GetColorRef).

HOW. Hold `PDFIUM_LOCK` from opening a document until it is closed. It is re-entrant, so a helper
that itself takes the lock may be called with it held. PDF parsing becomes one-at-a-time; every
other format still runs in parallel.
"""
from __future__ import annotations

import threading

PDFIUM_LOCK = threading.RLock()
