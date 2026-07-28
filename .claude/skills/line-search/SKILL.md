---
name: line-search
description: Ad hoc self-service search over line-reaper's OpenSearch message history -- find past chat messages by keyword, or locate a file attachment (e.g. a quote/報價單) that was sent near a message mentioning it.
---

# line-search

Usage: `/line-search <query>` -- e.g. `/line-search 報價單` or `/line-search 上週跟客戶A的對話`.

line-reaper stores every LINE message (group chats + 1:1 DMs) in OpenSearch via an
external n8n ingestion workflow (see the project's README). This skill searches
that history directly. It is a live, read-only lookup for the operator to look
something up themselves -- it does not call the action-item classification
pipeline and does not write anything back to OpenSearch.

## What this can answer

- "Where's the quote/file that was mentioned in a message about X?" -- correlate
  a text mention with nearby file attachments via
  `app.services.document_search.find_files_near_mention`.
- "What did anyone say about X recently?" -- a plain full-text search over the
  `text` field of the `line-reaper-messages` index alias.
- "What was discussed in room Y around date Z?" -- a time-windowed and/or
  room-filtered search over the same index.

## What this CANNOT answer

- "What are my current open action items?" -- OpenSearch does NOT retain the
  LLM's classification verdict/description after a message is processed (see
  `app.services.opensearch_alerting.scan_and_alert`) -- only the `classified_at`
  timestamp gets set, the verdict itself is not persisted anywhere. The only
  record of "what was flagged as an action item" is whatever text was already
  pushed to the manager over LINE. Do not try to reconstruct this from
  OpenSearch queries -- tell the user to check their LINE chat history with the
  bot instead of guessing from message data.

## How to run a search

Run everything from the repo root so `.env` and the `app` package resolve
correctly. Do not hand-roll `curl`/raw HTTP calls or hardcode/guess
`OPENSEARCH_URL`/credentials -- always go through `app.config.get_settings()`
and `app.opensearch.client.OpenSearchClient` so index-alias naming, auth
handling, and settings resolution always match the real app code.

**File/mention correlation** (use when the query is about locating a file):

```bash
uv run python -c "
from app.config import get_settings
from app.opensearch.client import OpenSearchClient
from app.services.document_search import find_files_near_mention

settings = get_settings()
client = OpenSearchClient(settings.opensearch_url, settings.opensearch_username, settings.opensearch_password)
try:
    results = find_files_near_mention(client, keyword='<QUERY>')
    for r in results:
        m = r['mention']
        print(m.get('ts'), m.get('room_name') or m.get('room_id'), ':', m.get('text'))
        for f in r['candidate_files']:
            print('  ->', f.get('file_name') or f.get('file_uri'), f.get('message_type'))
finally:
    client.close()
"
```

**Plain keyword search** (use for general "what was said about X" queries):

```bash
uv run python -c "
from app.config import get_settings
from app.opensearch.client import OpenSearchClient

settings = get_settings()
client = OpenSearchClient(settings.opensearch_url, settings.opensearch_username, settings.opensearch_password)
try:
    result = client.search('line-reaper-messages', {
        'query': {'match': {'text': '<QUERY>'}},
        'sort': [{'ts': 'desc'}],
        'size': 20,
    })
    for hit in result['hits']['hits']:
        src = hit['_source']
        print(src.get('ts'), src.get('room_name') or src.get('room_id'), src.get('user_name'), ':', src.get('text'))
finally:
    client.close()
"
```

Substitute `<QUERY>` with the actual term from the user's `/line-search`
argument (quote it properly for the shell -- do not interpolate untrusted
characters unescaped). Pick whichever of the two snippets above fits the
question; if unsure whether the user wants a file or a general answer, run
the plain keyword search first and only fall back to the file-correlation
query if the results or the phrasing suggest a document is being asked
about.

Summarize the results conversationally in Traditional Chinese (繁體中文) --
include timestamps and room names when available, and say plainly when
nothing matched instead of guessing or fabricating an answer.
