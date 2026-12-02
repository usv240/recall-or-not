Title options:

1. **Recall or Not? Beat the AI at spotting recalled gear. The federal record has the final word.** (pick)
2. Recall or Not? A game show where the AI reads the label and the live CPSC record makes the call
3. Empty Your Pockets: a recall game show on Amazon Bedrock

---

# Recall or Not? Beat the AI at spotting recalled gear. The federal record has the final word.

**Asked from memory, AI got 1 of 12 real recalls right. Recall or Not? got 12 of 12** by letting Claude Sonnet 4.6 on Amazon Bedrock read the label and the live US CPSC recall database decide.

Live app: https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/ | Code: https://github.com/usv240/recall-or-not | Video: https://youtu.be/eaY0og7Gt9k

Why me: I have spent this year building product-recall tools, for secondhand baby gear and for recall refunds. Every time, the hardest part was the same: people never hear about a recall, and an AI asked from memory sounds just as sure when it is wrong. Today I wanted the fun version that anyone at re:Invent can play with the power bank in their bag.

## What I built and the problem it solves

Recall or Not? is a game show for the things in your pocket. Photograph the label on a power bank, earbuds, a charger or baby gear and answer one question: recalled or not?

Three contestants play: you, the AI alone answering from memory, and The Record, where Claude reads the label and code checks the live U.S. Consumer Product Safety Commission (CPSC) recall database. A host voice reads the verdict and a shared scoreboard keeps the tally.

Why it matters:

- Anker recalled more than 1 million power banks in June 2025 for fire and burn hazards. ([CPSC](https://www.cpsc.gov/Recalls))
- Consumer Reports found banned or recalled children's products for sale on all four online marketplaces it checked in 2026. ([Consumer Reports](https://www.consumerreports.org/babies-kids/how-to-avoid-unsafe-used-baby-gear-when-shopping-online-a7805010094/))
- Kids In Danger reported that 22% of recalled children's products were returned, replaced or repaired (2022 recalls). ([6abc](https://6abc.com/post/kids-in-danger-recall-report-children-product-safety/15296263/))

The insight, and my answer to "the best use of a model takes it": use a model for what it does best. Claude reads fine print on a tiny label accurately, and Haiku double-checks the model number. Recalls announced after a model's training cutoff live only in the record. So the model reads, and the live record decides.

## How I built it

**How I used Amazon Bedrock**

- **Claude Sonnet 4.6** (`us.anthropic.claude-sonnet-4-6`) reads the label photo into structured output (brand, product, model number, date code) through a Converse API tool schema.
- **Claude Haiku 4.5** (`us.anthropic.claude-haiku-4-5-20251001-v1:0`) cross-examines the photo, reading only the model number. If the two readings differ, the host calls "OBJECTION" and asks for a close-up. Haiku also plays the AI alone contestant, answering from memory with no live data.
- **Code makes the call.** The Lambda searches the live CPSC recall record and matches brand plus model number in code.
- **Failover:** on throttling or an error, calls move to `global.anthropic.claude-sonnet-4-6`, then Haiku 4.5.

Why each model: Sonnet 4.6 for the hardest job, small print at an angle on a real label. Haiku 4.5 as an independent second reader because it is fast and cheap enough to run on every round, and as the AI alone because a fast model answering from memory is what many apps ship today.

**AWS services**

- **AWS Lambda** with a Function URL (Python 3.12, boto3 only) serves the game, the API and the MCP endpoint.
- **Amazon DynamoDB** keeps the shared scoreboard and hashed developer keys.
- **Amazon Polly** generative voice Matthew is the host.
- **AWS X-Ray** and **Amazon CloudWatch** trace and log every round.

**Break it on purpose.** Two switches in the game knock out the main Bedrock model or take the live recall feed offline, live. Calls fail over to `global.anthropic.claude-sonnet-4-6` through a cross-Region inference profile, and the record answers from a cached CPSC snapshot. With both knocked out at once, the Anker round still returned RECALLED in under 6 seconds, and the result shows which model answered each step.

**Observability and scale.** Each round writes one CloudWatch Embedded Metric Format line, so latency per step, failovers, cached answers and AI alone accuracy become custom metrics on a `recall-or-not` dashboard next to Lambda errors, throttles and p95 duration. AWS X-Ray traces every call. Lambda and DynamoDB on demand scale per request.

**For developers:** create an API key and call `POST /v1/check`, or add the `check_recall` tool to any agent through the MCP endpoint at `/mcp`.

The reusable pattern is one line: **the model reads, the record decides.** It works for any rule or registry check, from product recalls to license lookups.

## The proof

On 12 real products (9 recalled in 2025 and 2026, 3 with no recall), asked 3 times each: **AI alone: 1 of 12 right. The record: 12 of 12.** The AI alone said "not recalled" for all 9 recalls, every time, and it called 2 unrecalled products recalled. Recompute with `python bench/run_bench.py`; results in `data/bench.json`. Live rounds call the model fresh each time, so a single round can differ from the bench run.

## What I learned

The AI alone gave the same answer in all 3 bench runs for every product, including all 9 recalls it missed. Its confidence looked identical whether it was right or wrong, so the live record makes the call and the model does the reading.

## What I would build next

- A Bedrock Guardrail on the free-text input and per-key rate limits on the developer API.
- Marketplace listing checks: paste a listing URL and check it before you buy.
- NHTSA car seat recalls.
- FDA recalls for food, medicine and devices.

## Try it

- Live app: https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/
- Code: https://github.com/usv240/recall-or-not
