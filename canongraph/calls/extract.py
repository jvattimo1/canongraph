"""The extractor seam: bytes -> an ExtractedDoc whose text is the rendered call."""
from __future__ import annotations

from typing import Optional, Tuple

from . import parsers, render

CALL_REFUSED = "call_refused"
REFUSED_NOTE = ("this file reads like an agenda or a schedule (its speakers are times of day), so it "
                "is not read as a call. If it is a call, say so and CanonGraph will import it as one")


def extract_call_ex(data: bytes, filename: str, required: bool = False, ext: Optional[str] = None):
    """(the call a file is as a document or None, refused). `refused` (cg291): the file read as turns
    but as an agenda; the person may say it is a call (`inword`). With `required` a caption file
    that is refused raises NotReadable carrying the code `call_refused`."""
    tr, refused = parsers.detect_ex(data, filename, ext)
    if refused:
        from . import inword, notcall
        if notcall.is_marked(data):                    # "this is not a call" was said: no offer again
            refused = False
        elif inword.is_marked(data):                   # "it is a call" was said: read it as one
            tr, _ = parsers.detect_ex(data, filename, ext, force=True)
            if tr is not None:
                tr.extra = dict(tr.extra or {}, at_your_word=True)
            refused = False
    if tr is not None:
        from . import notcall
        if notcall.is_marked(data):          # the person said this file is not a call: plain text
            from ..extract import text as _text
            return _text.extract_plain(data, filename), False
    if tr is None:
        if not required:
            return None, refused
        from ..extract.base import NotReadable
        if refused:
            raise NotReadable(REFUSED_NOTE[0].upper() + REFUSED_NOTE[1:] + ".", CALL_REFUSED)
        raise NotReadable("this caption file has no speaker turns CanonGraph can read (fewer "
                          "than three timed cues) — export the transcript again, or import it "
                          "as text", "no_text")
    return render.to_extracted(tr), False


def extract_call(data: bytes, filename: str, required: bool = False, ext: Optional[str] = None):
    """The call a file is as a document, or None (`required=False`) / NotReadable (`required`)."""
    return extract_call_ex(data, filename, required, ext)[0]
