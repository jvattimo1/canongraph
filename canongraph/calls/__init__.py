"""Calls & transcripts (cg50): a call is a SOURCE, like a document, with speakers and minutes.

    parsers   WebVTT / SRT / Teams .docx / Otter-Fireflies-Granola text / chat logs / JSON
              -> one `model.Transcript`
    render    the Transcript as the stored document text (one `[12:34] Speaker: words` line per
              turn) and back; sections so a passage is cited "12:34 · Speaker"
    people    speakers resolved against the memory's existing people (exact / alias only)
    digest    the call's figures, decisions, action items and where it disagrees with documents
    service   list_calls / get_call (REST, MCP and the app's Calls tab read these)
"""
