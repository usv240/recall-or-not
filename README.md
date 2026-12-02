# Recall or Not?

**Demo video (49 s, narrated):** https://github.com/usv240/recall-or-not/blob/main/docs/demo.mp4

**Empty your pockets. Beat the AI. The federal record has the final word.**

Live app: https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/

| Play | Verdict | Developers |
| --- | --- | --- |
| ![Play a round](docs/screenshots/1-play.png) | ![The verdict](docs/screenshots/2-verdict.png) | ![API and MCP](docs/screenshots/3-developers.png) |
| ![What Claude Sonnet 4.6 read off the label, and Haiku 4.5 cross-examining the model number](docs/screenshots/2b-what-sonnet-saw.png) | ![Mobile](docs/screenshots/4-mobile.png) | |

## What it is

Recall or Not? is a game show built on Amazon Bedrock. You photograph the label on something you carry, like a power bank, earbuds, a charger or baby gear. Three contestants answer one question: recalled or not?

1. **You** tap Recalled or Not recalled.
2. **The AI alone** answers from memory with no live data. A model's memory stops at its training cutoff, so recent recalls are outside what it knows.
3. **The Record** reads the label with Claude, double-checks the model number with a second model, then searches the live U.S. Consumer Product Safety Commission (CPSC) recall database. Code makes the call, not a model.

A host voice from Amazon Polly reads the verdict, and a shared scoreboard keeps the tally of You vs the AI alone vs The Record.

## How to play

1. Open the live app.
2. Take a photo of a product label, pick a preset, or type the label text.
3. Make your guess: Recalled or Not recalled.
4. Watch the testimony, the cross-examination and the AI alone's answer, then hear the host read the record's verdict with a link to the CPSC recall notice when there is a match.

Possible verdicts: **RECALLED**, **NO RECALL FOUND**, **OBJECTION** (the two label readings differ on the model number, so the host asks for a close-up and makes no ruling) and **UNREADABLE**.

## How it works

```mermaid
flowchart LR
    P[Label photo] --> S[Claude Sonnet 4.6 reads the label]
    S --> H[Claude Haiku 4.5 cross-examines the model number]
    H --> C[Code checks the live CPSC record]
    C --> V[Verdict]
    V --> Y[Amazon Polly host reads it]
    P --> A[AI alone: Claude Haiku 4.5 from memory]
    A --> V
    V --> D[(DynamoDB scoreboard)]
```

## Amazon Bedrock models

| Role | Model ID | Why |
| --- | --- | --- |
| Label reader | `us.anthropic.claude-sonnet-4-6` | Strong vision; returns brand, product, model number, date code and confidence as structured output through a Converse API tool schema |
| Cross-examiner | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Fast, independent second read of only the model number; a mismatch triggers OBJECTION |
| AI alone contestant | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Answers from memory with no live data, to show what a training cutoff misses |
| Failover | `global.anthropic.claude-sonnet-4-6` | Used in order on throttling or an error |

The final verdict comes from code: it matches brand plus model number against the live CPSC record.

## AWS services

| Service | Role |
| --- | --- |
| AWS Lambda (Function URL) | One Python 3.12 function, boto3 only, serves the web page, the API and the MCP endpoint |
| Amazon Bedrock | Label reading, cross-examination and the AI alone contestant |
| Amazon DynamoDB | Shared scoreboard and hashed developer API keys |
| Amazon Polly | Generative voice Matthew as the host |
| AWS X-Ray | Traces each round |
| Amazon CloudWatch | Logs and metrics |

## API

Create a key:

```bash
curl -X POST https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/api/keys \
  -H "content-type: application/json" \
  -d '{"name":"my-app"}'
# {"api_key":"ron_..."}
```

Check a product (send `label_text`, `image_b64` as JPEG base64 without the data: prefix, or `preset_id`):

```bash
curl -X POST https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/v1/check \
  -H "content-type: application/json" \
  -H "x-api-key: ron_..." \
  -d '{"label_text":"Anker PowerCore 10000 Model A1263"}'
```

Response shape (abbreviated):

```json
{
  "id": "g_abc123",
  "testimony": {"brand": "Anker", "product": "PowerCore 10000 power bank", "model_number": "A1263", "confidence": "high", "read_by": "us.anthropic.claude-sonnet-4-6"},
  "cross_exam": {"model_number": "A1263", "agrees": true, "read_by": "us.anthropic.claude-haiku-4-5-20251001-v1:0"},
  "ai_alone": {"answer": "recalled|not_recalled", "reason": "...", "model": "..."},
  "record": {
    "verdict": "RECALLED|NO_RECALL_FOUND|OBJECTION|UNREADABLE",
    "as_of": "2026-12-01",
    "match": {"recall_number": "...", "title": "...", "date": "...", "hazard": "...", "remedy": "...", "url": "https://www.cpsc.gov/Recalls/...", "matched_on": ["brand", "model A1263"]},
    "candidates_checked": 8,
    "query": "Anker"
  },
  "host_line": "The record says...",
  "timings_ms": {"read": 0, "cross_exam": 0, "ai_alone": 0, "record": 0, "total": 0}
}
```

## MCP

Endpoint: `POST /mcp` (streamable HTTP, JSON-RPC 2.0, stateless). Tool: `check_recall` with `label_text` or `image_b64`. It returns the verdict JSON as text content.

Client config:

```json
{
  "mcpServers": {
    "recall-or-not": {
      "type": "http",
      "url": "https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/mcp"
    }
  }
}
```

## Reuse this pattern

**The model reads, the record decides.** A model turns a messy input (a photo, a label, a document) into structured fields. A second model checks the one field that matters. Code compares those fields against an authoritative live source and makes the call. Swap the CPSC record for any registry or rulebook: vehicle recalls, food and drug recalls, license lookups or compliance lists.

## The proof

On 12 real products (9 recalled in 2025 and 2026, 3 with no recall), asked 3 times each: **AI alone: 1 of 12 right. The record: 12 of 12.** The AI alone said "not recalled" for all 9 recalls, every time, and it called 2 unrecalled products recalled. Recompute with `python bench/run_bench.py`; results in `data/bench.json`.

## Deploy it yourself

```bash
python infra/deploy.py
```

- Uses boto3 only and deploys to us-west-2.
- Creates the DynamoDB table, the IAM role, the Lambda function with X-Ray tracing and the Function URL, then prints the URL.
- Your account needs Amazon Bedrock model access to Claude Sonnet 4.6 and Claude Haiku 4.5.

## Safety

The verdict reads "No recall found in the CPSC record as of <date>", with a link to check the maker's site. When no match is found, the verdict reads: "No recall found in the CPSC record as of <date>. Check the maker's site." When the two label readings disagree on the model number, it asks for a close-up instead of ruling.

## References

- CPSC recalls: https://www.cpsc.gov/Recalls
- CPSC Recalls API information: https://www.cpsc.gov/Recalls/CPSC-Recalls-Application-Program-Interface-API-Information
- SaferProducts.gov: https://www.saferproducts.gov/
- Consumer Reports on recalled baby gear for sale online: https://www.consumerreports.org/babies-kids/how-to-avoid-unsafe-used-baby-gear-when-shopping-online-a7805010094/
- Kids In Danger recall report (6abc): https://6abc.com/post/kids-in-danger-recall-report-children-product-safety/15296263/

Built during the session at the AWS re:Invent 2026 Builder Loft with parallel Claude Code agents.
