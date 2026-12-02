# Recall or Not? Build contract (shared by every agent)

Day 2 "Prompt and Circumstance": a FUN, single-purpose app on Amazon Bedrock. Deadline: submission starts 4:45 PM PT.

## One line
"Empty your pockets. Beat the AI. The federal record has the final word."
A game show. The player photographs the label of something they carry (power bank, earbuds, charger, baby gear). Three contestants answer "Recalled or not?":
1. **You** (the player taps Recalled or Not recalled).
2. **The AI alone**: Claude Haiku 4.5 with no live data, answering from memory (it has a training cutoff, so it misses recent recalls).
3. **The Record**: Claude Sonnet 4.6 reads the label (brand, product, model number, date code) as structured output; Claude Haiku 4.5 independently re-reads ONLY the model number (cross-examination); code searches the LIVE CPSC recall database (saferproducts.gov) and matches brand plus model number in code. Code decides, never a model.
The host (Amazon Polly generative voice "Matthew") reads the result. A shared scoreboard (DynamoDB) tallies You vs AI alone vs The Record.

Safety rule: never say "safe". Not found means: "No recall found in the CPSC record as of <date>. Check the maker's site."
If Sonnet and Haiku disagree on the model number: verdict "OBJECTION": ask for a close-up, no ruling.

## Files and owners (one owner per file)
- `app/handler.py`, `app/record.py`, `app/models.py`: backend agent
- `web/index.html`: frontend agent (single file, inline CSS and JS, no build step)
- `data/presets.json`, `data/bench.json`, `bench/run_bench.py`: proof agent
- `README.md`, `SUBMISSION.md`: writer agent
- `infra/deploy.py`: lead only

## Runtime
One AWS Lambda (Python 3.12, boto3 only, no other packages; HTTP with urllib) behind a Function URL, us-west-2.
Env: TABLE_NAME, READER_MODEL_ID=us.anthropic.claude-sonnet-4-6, CHECKER_MODEL_ID=us.anthropic.claude-haiku-4-5-20251001-v1:0, BACKUP_MODEL_IDS (comma list; on throttling or error fall back in order).
Static files are packed at `web/index.html`, `data/*.json` (relative to the Lambda root).

## HTTP API (JSON, CORS open)
- `GET /` -> web/index.html
- `GET /api/health` -> {"ok":true,"models":{...},"region":...}
- `GET /api/presets` -> data/presets.json (list of {id,title,image_url,hint,label_text})
- `GET /api/scoreboard` -> {"you":{"right":n,"played":n},"ai":{...},"record":{...},"games":n}
- `GET /api/bench` -> data/bench.json
- `POST /api/play` body: {"image_b64": "<jpeg base64, no data: prefix>" OR "label_text": "<typed label text for bring-your-own text>" OR "preset_id": "...", "guess": "recalled"|"not_recalled"|null}
  Response:
  ```json
  {
    "id": "g_abc123",
    "testimony": {"brand":"Anker","product":"PowerCore 10000 power bank","model_number":"A1263","date_code":"...","upc":"...","confidence":"high|medium|low","read_by":"us.anthropic.claude-sonnet-4-6"},
    "cross_exam": {"model_number":"A1263","agrees":true,"read_by":"us.anthropic.claude-haiku-4-5-20251001-v1:0"},
    "ai_alone": {"answer":"recalled|not_recalled","reason":"...","model":"...","right":true},
    "record": {"verdict":"RECALLED|NO_RECALL_FOUND|OBJECTION|UNREADABLE","as_of":"2026-12-01",
               "match":{"recall_number":"25-xxx","title":"...","date":"2025-06-12","hazard":"...","remedy":"...","url":"https://www.cpsc.gov/Recalls/...","image":"...","units":"...","matched_on":["brand","model A1263"]},
               "candidates_checked": 8, "query": "Anker"},
    "you": {"guess":"recalled","right":true},
    "host_line": "The record says... RECALLED. ...",
    "audio_b64": "<mp3 base64 from Polly>",
    "timings_ms": {"read":0,"cross_exam":0,"ai_alone":0,"record":0,"voice":0,"total":0},
    "scoreboard": {...}
  }
  ```
- `POST /api/keys` body {"name":"..."} -> {"api_key":"ron_..."} (stored hashed in DynamoDB)
- `POST /v1/check` header `x-api-key`, same body as /api/play without guess -> same JSON minus audio
- `POST /mcp` streamable HTTP JSON-RPC 2.0, stateless: initialize, tools/list, tools/call with tool `check_recall` {label_text?, image_b64?} -> text content with the verdict JSON.

## House style (site and docs)
Light mode default plus dark toggle; mobile and desktop; no emojis; no em dashes; positive or neutral wording only; i buttons (hover and tap) on every feature; plain-English explanations for a first-time visitor and a judge; exact model IDs and the full tech stack visible on the page.
