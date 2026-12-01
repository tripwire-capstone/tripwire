"""Short previews of a trace's input and output, for the Traces page's list.

The poller stores one per trace from the root span it already reads, so listing traces never asks
Laminar. A root span holds whatever the app's top-level function took in and returned, so the shape
depends on the app: text stays text; anything else (rag_app returns {"answer": ..., "sources": ...})
becomes one line of JSON, the way the judge reads it. Nothing guesses at field names. Tripwire's
setup instructions ask apps to make that step's input the user's message and its output the reply.

Laminar stores input/output as JSON text, and the poll query sends only the start of it (enough to
fill a preview without moving whole conversations), so the JSON may arrive cut short.
"""

import json

PREVIEW_CHARS = 200    # what the list shows; the page clips it further to fit
FETCH_CHARS = 2000     # what the poll query reads, so JSON escapes still decode before the cut


def preview(raw):
    """Laminar's input/output JSON text (maybe cut short) -> one line of at most PREVIEW_CHARS, or None."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        value = _cut_json_string(raw) if raw.startswith('"') else raw
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())   # one line: the list has no room for line breaks
    return text[:PREVIEW_CHARS] or None


def _cut_json_string(raw):
    """A JSON string cut off by the length limit, e.g. '"Hi\\nthe' -> 'Hi\\nthe'.

    The cut may land inside an escape (a lone backslash, or half of a \\u0041), so drop up to a
    few trailing characters until it decodes. Anything that still won't decode is shown as is.
    """
    body = raw[1:]
    for drop in range(min(7, len(body) + 1)):
        try:
            return json.loads('"' + body[:len(body) - drop] + '"')
        except ValueError:
            continue
    return raw
