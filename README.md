# Recall or Not?

**Empty your pockets. Beat the AI. The federal record has the final word.**

**Asked from memory, AI got 1 of 12 real recalls right. Recall or Not? got 12 of 12.**

- Live app: https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/
- Demo video (49 seconds, narrated): https://youtu.be/eaY0og7Gt9k

![Recall or Not? cover](docs/screenshots/0-cover.png)

| The verdict | What Claude read off the label | Mobile |
| --- | --- | --- |
| ![The verdict](docs/screenshots/2-verdict.png) | ![What Claude Sonnet 4.6 read off the label, and Claude Haiku 4.5 double-checking the model number](docs/screenshots/2b-what-sonnet-saw.png) | ![Mobile](docs/screenshots/4-mobile.png) |

## What it is

Recall or Not? is a game show built on Amazon Bedrock. You show it the label on something you carry, like a power bank, a charger or baby gear. Three contestants answer one question: is this product recalled?

1. **You** tap Recalled or Not recalled.
2. **The AI alone** (Claude Haiku 4.5) answers from memory, with no live data. A model's memory stops at its training cutoff, so recent recalls are outside what it knows.
3. **The Record** reads the label with Claude, double-checks the model number with a second Claude model, then searches the live U.S. Consumer Product Safety Commission (CPSC) recall database. Code makes the final call, not a model.

An Amazon Polly host voice reads the verdict, and a shared scoreboard keeps the tally of You vs the AI alone vs The Record.

## How to play

1. Open the live app.
2. Choose an input: **Photo** (take or upload a label photo), **Type the label**, or **Pick an item** from the ready-made list.
3. Lock in your guess: Recalled or Not recalled.
4. Press **Ask the record**. You see what Claude read, the model number double-check, the AI alone's answer, and the verdict with a link to the CPSC recall notice when there is a match. The host reads it out loud.
5. Optional: tick the **Break it on purpose** switches ("Knock out the main Bedrock model" and "Take the live recall database offline") to watch the backups take over. A Resilience panel shows what took over.

Possible verdicts: **RECALLED**, **NO RECALL FOUND**, **OBJECTION** (the two readings of the model number differ, so the host asks for a close-up instead of ruling) and **UNREADABLE**.

## How it works

```mermaid
flowchart LR
    P[Label photo or text] --> S[Claude Sonnet 4.6 reads the label]
    S --> H[Claude Haiku 4.5 double-checks the model number]
    H --> C[Code checks the live CPSC recall API]
    C --> V[Verdict]
    V --> Y[Amazon Polly host reads it]
    P --> A[AI alone: Claude Haiku 4.5 answers from memory]
    A --> V
    V --> D[(DynamoDB scoreboard)]
```

The models turn a messy label into clean fields. Code matches brand plus model number against the CPSC record and decides the verdict.

## Amazon Bedrock models

| Role | Model ID | Why |
| --- | --- | --- |
| Label reader | `us.anthropic.claude-sonnet-4-6` | Strong vision. Returns brand, product, model number and confidence as structured output through a Converse API tool schema. |
| Model number double-check | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Fast, independent second read of only the model number. A mismatch gives OBJECTION. |
| AI alone contestant | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Answers from memory with no live data, to show what a training cutoff misses. |
| Failover | `global.anthropic.claude-sonnet-4-6` | Next in line when a call is throttled or fails, followed by Claude Haiku 4.5. |

## AWS services

| Service | Role |
| --- | --- |
| AWS Lambda with a Function URL | One Python 3.12 function (boto3 only) serves the web page, the API and the MCP endpoint. |
| Amazon Bedrock (Converse API with a tool schema) | Label reading, the model number double-check and the AI alone contestant. |
| Amazon Polly | Generative voice Matthew as the host (neural engine as a backup). |
| Amazon DynamoDB | Shared scoreboard and hashed developer API keys. |
| Amazon CloudWatch | Logs, Embedded Metric Format (EMF) metrics per round (latency per step, games, failovers, cached record answers) and a dashboard named `recall-or-not`. |
| AWS X-Ray | Active tracing on the Lambda function. |

## Reliability

- **Model failover chain.** Every Bedrock call starts with its main model. On throttling or an error it moves to `global.anthropic.claude-sonnet-4-6` (Claude Sonnet 4.6 in another Region through a global inference profile), then to Claude Haiku 4.5.
- **Cached CPSC snapshot.** If the live CPSC API does not answer, the check uses `data/cpsc_cache.json`, a saved snapshot of the record, and the result says so.
- **Break it on purpose.** Two switches in the app knock out the main model and the live recall feed on a real round, so anyone can watch the failover work. The result shows a Resilience panel listing what took over.

## The proof

We tested 12 real products: 9 recalled in 2025 and 2026, and 3 with no recall. The AI alone was asked 3 times per product (Claude Haiku 4.5, from memory).

| Contestant | Right answers |
| --- | --- |
| AI alone (from memory) | 1 of 12 |
| The Record (live CPSC check) | 12 of 12 |

The AI alone said "not recalled" for all 9 recalled products, on every try, and called 2 of the 3 unrecalled products recalled. Its answers were the same on all 3 tries for every product. Full results, with each answer and reason, are in [`data/bench.json`](data/bench.json).

Rerun it (needs AWS credentials with Bedrock access):

```bash
python bench/run_bench.py
```

## For developers

The same check is available as a REST API and as an MCP server.

**1. Create an API key**

```bash
curl -X POST https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/api/keys \
  -H "content-type: application/json" \
  -d '{"name":"my-app"}'
# {"api_key":"ron_..."}
```

**2. Check a product** (send `label_text`, `image_b64` as base64 without the `data:` prefix, or `preset_id`)

```bash
curl -X POST https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/v1/check \
  -H "content-type: application/json" \
  -H "x-api-key: ron_..." \
  -d '{"label_text":"Anker PowerCore 10000 Model A1263"}'
```

The response includes what Claude read (`testimony`), the double-check (`cross_exam`), the AI alone's answer (`ai_alone`), and the `record` with the `verdict` and the matching CPSC recall (number, title, date, hazard, remedy and link).

**3. Use it from an AI assistant over MCP**

Endpoint: `POST /mcp` (streamable HTTP, JSON-RPC 2.0, stateless). Tool: `check_recall` with `label_text` or `image_b64`.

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

## Testing instructions

**Quick test in the live app (about 2 minutes)**

1. Open https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/
2. Choose **Pick an item**, select **Anker PowerCore 10000 power bank**, make a guess, then press **Ask the record**.
3. Expected: **RECALLED**, matched to CPSC recall 25-338 from June 12, 2025, with a link to the recall notice.
4. Pick **Belkin BoostCharge 10K power bank** (model BPB011). Expected: **NO RECALL FOUND**.
5. Tick both **Break it on purpose** boxes and ask again. Expected: the round still finishes, and the Resilience panel shows the model failover and the cached CPSC record.

**Health check**

```bash
curl https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/api/health
```

**Local record matching tests** (calls the live CPSC API, no AWS needed)

```bash
cd app && python test_record.py
```

**Deploy it yourself**

```bash
python infra/deploy.py
```

- Needs Python with boto3 and AWS credentials. Deploys to us-west-2.
- Your account needs Amazon Bedrock model access to Claude Sonnet 4.6 and Claude Haiku 4.5.
- Creates the DynamoDB table, the IAM role, the Lambda function with X-Ray tracing, the Function URL and the CloudWatch dashboard, then prints the URL.

## Repository layout

| Path | What it holds |
| --- | --- |
| `app/` | Lambda code: `handler.py` (web, API, MCP), `models.py` (Bedrock calls and failover), `record.py` (CPSC lookup and matching) |
| `web/index.html` | The game page |
| `data/` | Ready-made items, label images, the cached CPSC snapshot and the bench results |
| `bench/` | `run_bench.py` (the proof) and `make_labels.py` (label images) |
| `infra/deploy.py` | One-command deploy with boto3 |
| `docs/` | Screenshots and the demo video |

## Reuse this pattern

**The model reads, the record decides.** A model turns a messy input (a photo, a label, a document) into structured fields. A second model checks the one field that matters most. Code compares those fields against an authoritative live source and makes the call. Swap the CPSC record for any registry: vehicle recalls, food and drug recalls, license lookups or compliance lists.

## Research and references

- **CPSC recalls.** The source of truth for every verdict, including the Anker PowerCore 10000 (A1263) power bank recall, number 25-338, June 12, 2025: https://www.cpsc.gov/Recalls
- **CPSC Recalls API.** The live data source the app queries: https://www.saferproducts.gov/RestWebServices/Recall
- **Consumer Reports (2026).** How recalled baby gear still shows up for sale online: https://www.consumerreports.org/babies-kids/how-to-avoid-unsafe-used-baby-gear-when-shopping-online-a7805010094/
- **Kids In Danger recall report, via 6abc.** How many recalled children's products stay in homes after a recall: https://6abc.com/post/kids-in-danger-recall-report-children-product-safety/15296263/
- **Fisher-Price Rock 'n Play.** A recall that had to be announced again, with at least eight deaths after the first recall: https://www.cpsc.gov/Recalls/2023/Fisher-Price-Reannounces-Recall-of-4-7-Million-Rock-n-Play-Sleepers-At-Least-Eight-Deaths-Occurred-After-Recall

Built during the session at the AWS re:Invent 2026 Builder Loft with parallel Claude Code agents.
