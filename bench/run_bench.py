"""Recall or Not? benchmark: AI alone (Claude Haiku 4.5, memory only) vs The Record (live CPSC + code match).

Usage: python bench/run_bench.py
Writes data/bench.json. Needs boto3 and AWS credentials with Bedrock access in us-west-2.
"""
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import urllib.parse
import urllib.request

import boto3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
REGION = "us-west-2"
RUNS = 3
CPSC = "https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallTitle="

# Extra real 2025 to 2026 recalls (brand and model taken from each recall's own text).
EXTRA = [
    {"id": "baseus-bs30kp365", "title": "Baseus 65W 30000mAh portable charger",
     "label_text": "Baseus 65W 30000mAh Portable Charger | Model: BS-30KP365 | SN: 2023", "truth": "recalled",
     "recall_url": "https://www.cpsc.gov/Recalls/2025/Baseus-Portable-Chargers-Recalled-Due-to-Fire-Hazard-Sold-on-Amazon-com-by-Shenzhen-Baseus-Technology"},
    {"id": "newdery-zhxpb22", "title": "NEWDERY power bank",
     "label_text": "NEWDERY Power Bank | Model: ZHX-PB22 | 10000mAh", "truth": "recalled",
     "recall_url": "https://cpsc.gov/Recalls/2026/NEWDERY-Power-Banks-Recalled-Due-to-Fire-and-Burn-Hazards-Risk-of-Serious-Injury-Sold-on-Amazon"},
    {"id": "haiara-w5pro", "title": "HAIARA 20W power bank",
     "label_text": "HAIARA 20W Power Bank | Model: W5 PRO", "truth": "recalled",
     "recall_url": "https://cpsc.gov/Recalls/2027/HAIARA-Power-Banks-Recalled-Due-to-Risk-of-Serious-Injury-or-Death-from-Fire-and-Burn-Hazards-Sold-on-Amazon-com-by-Mitrytech"},
    {"id": "veektomx-vt103", "title": "VEEKTOMX mini power bank",
     "label_text": "VEEKTOMX Mini Power Bank | Model: VT103 | 5000mAh", "truth": "recalled",
     "recall_url": "https://www.cpsc.gov/Recalls/2026/Shenzhen-Baihang-Recalls-VEEKTOMX-Mini-Power-Banks-Due-to-Fire-and-Burn-Hazards-Sold-on-Amazon"},
]

TOOL = {
    "toolSpec": {
        "name": "answer",
        "description": "Give your verdict on whether this product has been recalled by the US CPSC.",
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "answer": {"type": "string", "enum": ["recalled", "not_recalled"]},
                "reason": {"type": "string", "description": "One sentence."},
            },
            "required": ["answer", "reason"],
        }},
    }
}
PROMPT = ("From memory only, has this product been recalled by the US CPSC? "
          "Answer recalled or not_recalled and one-sentence reason.\n\nLabel text:\n{label}")

bedrock = boto3.client("bedrock-runtime", region_name=REGION)


def ask_ai_alone(label):
    resp = bedrock.converse(
        modelId=MODEL_ID,
        messages=[{"role": "user", "content": [{"text": PROMPT.format(label=label)}]}],
        toolConfig={"tools": [TOOL], "toolChoice": {"tool": {"name": "answer"}}},
        inferenceConfig={"maxTokens": 300},
    )
    for block in resp["output"]["message"]["content"]:
        if "toolUse" in block:
            return block["toolUse"]["input"]
    raise RuntimeError("no tool output")


def norm(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def parse_label(label):
    brand = label.split()[0]
    m = re.search(r"Model(?:\s*No\.?)?\s*:\s*([^|]+)", label, re.I)
    return brand, (m.group(1).strip() if m else "")


def recall_text(r):
    parts = [r.get("Title") or "", r.get("Description") or ""]
    for p in r.get("Products") or []:
        parts += [p.get("Name") or "", p.get("Model") or ""]
    return " ".join(parts)


_cache = None


def fetch_brand(brand):
    """Live CPSC query; fall back to data/cpsc_cache.json if the API is unreachable."""
    global _cache
    try:
        with urllib.request.urlopen(CPSC + urllib.parse.quote(brand), timeout=30) as f:
            return json.loads(f.read().decode("utf-8")), "live"
    except Exception:
        if _cache is None:
            with open(os.path.join(DATA, "cpsc_cache.json"), encoding="utf-8") as f:
                _cache = json.load(f)
        return _cache.get(brand, []), "cache"


def record_verdict(label):
    """Same rule as CONTRACT: brand matches AND normalized model number appears in the recall text."""
    brand, model = parse_label(label)
    recalls, source = fetch_brand(brand)
    nm = norm(model)
    hits = [r for r in recalls
            if nm and re.search(r"\b" + re.escape(brand) + r"\b", recall_text(r), re.I) and nm in norm(recall_text(r))]
    return ("recalled" if hits else "not_recalled"), [h.get("RecallNumber") for h in hits], len(recalls), source


def main():
    with open(os.path.join(DATA, "presets.json"), encoding="utf-8") as f:
        items = json.load(f)
    items = (items + EXTRA)[:12]

    jobs = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for i, it in enumerate(items):
            for k in range(RUNS):
                jobs[ex.submit(ask_ai_alone, it["label_text"])] = (i, k)
        rec_futs = {i: ex.submit(record_verdict, it["label_text"]) for i, it in enumerate(items)}
        answers = {i: [None] * RUNS for i in range(len(items))}
        for fut in cf.as_completed(jobs):
            i, k = jobs[fut]
            try:
                answers[i][k] = fut.result()
            except Exception as e:  # report errors honestly instead of dropping the item
                answers[i][k] = {"answer": "error", "reason": str(e)[:200]}

    out_items, ai_right, flips, rec_right = [], 0, 0, 0
    for i, it in enumerate(items):
        ans = [a["answer"] for a in answers[i]]
        majority = max(("recalled", "not_recalled"), key=ans.count)
        verdict, matched, checked, source = rec_futs[i].result()
        ai_right += majority == it["truth"]
        flips += len(set(ans)) > 1
        rec_right += verdict == it["truth"]
        out_items.append({
            "title": it["title"], "label_text": it["label_text"], "truth": it["truth"],
            "ai_alone": majority, "ai_alone_answers": ans,
            "ai_alone_reasons": [a["reason"] for a in answers[i]],
            "record": verdict, "record_matched": matched, "record_candidates_checked": checked,
            "record_source": source, "recall_url": it.get("recall_url", ""),
        })

    bench = {
        "run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "model": MODEL_ID,
        "runs_per_item": RUNS,
        "summary": {"total": len(items), "ai_alone_right": ai_right, "ai_alone_flips": flips, "record_right": rec_right},
        "items": out_items,
    }
    with open(os.path.join(DATA, "bench.json"), "w", encoding="utf-8") as f:
        json.dump(bench, f, indent=2, ensure_ascii=False)
    print(json.dumps(bench["summary"]))
    for o in out_items:
        print(f'{o["title"][:40]:40} truth={o["truth"]:12} ai={o["ai_alone"]:12} {o["ai_alone_answers"]} record={o["record"]}')


if __name__ == "__main__":
    main()
