"""Bedrock model calls (Converse API + forced tool use for structured output)."""
import os
import re

import boto3
from botocore.config import Config

REGION = os.environ.get("AWS_REGION", "us-west-2")
READER_MODEL_ID = os.environ.get("READER_MODEL_ID", "us.anthropic.claude-sonnet-4-6")
CHECKER_MODEL_ID = os.environ.get("CHECKER_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0")
BACKUP_MODEL_IDS = [m.strip() for m in os.environ.get(
    "BACKUP_MODEL_IDS", "global.anthropic.claude-sonnet-4-6,us.anthropic.claude-haiku-4-5-20251001-v1:0"
).split(",") if m.strip()]

_brt = boto3.client("bedrock-runtime", region_name=REGION,
                    config=Config(read_timeout=60, connect_timeout=5, retries={"max_attempts": 2, "mode": "standard"}))


class ModelError(Exception):
    pass


def image_format(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"GIF":
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "jpeg"


def _chain(primary):
    out = [primary]
    for m in BACKUP_MODEL_IDS:
        if m not in out:
            out.append(m)
    return out


CHAOS = set()      # "bedrock": the primary model is knocked out on purpose (Break it on purpose mode)
FAILOVERS = []     # models that failed this request, in order


def call_tool(primary_model, system, content, tool_name, tool_desc, schema, max_tokens=800):
    """Force the model to answer via a single tool. Returns (tool_input_dict, model_id_that_answered)."""
    last = None
    for model_id in _chain(primary_model):
        try:
            if "bedrock" in CHAOS and model_id == primary_model:
                raise ModelError("ThrottlingException (injected by Break it on purpose)")
            resp = _brt.converse(
                modelId=model_id,
                system=[{"text": system}],
                messages=[{"role": "user", "content": content}],
                inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
                toolConfig={
                    "tools": [{"toolSpec": {"name": tool_name, "description": tool_desc,
                                            "inputSchema": {"json": schema}}}],
                    "toolChoice": {"tool": {"name": tool_name}},
                },
            )
            for block in resp["output"]["message"]["content"]:
                if "toolUse" in block:
                    return block["toolUse"].get("input") or {}, model_id
            last = ModelError("no tool output")
        except Exception as e:  # try next backup
            last = e
            FAILOVERS.append({"model": model_id, "reason": str(e)[:80]})
            print('{"warn":"model_fallback","model":"%s","error":"%s"}' % (model_id, str(e)[:200].replace('"', "'")))
    raise ModelError(str(last)[:300])


def _nullify(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("null", "none", "unknown", "n/a", "na", "unreadable", "not visible"):
        return None
    return s


READER_SYSTEM = (
    "You are a careful court reporter transcribing a consumer product label for a CPSC recall check. "
    "Only transcribe what is actually printed on the label or in the given text. Never guess or infer a model number "
    "from the product's appearance or your memory. If a field is not clearly readable, return null for it. "
    "model_number is the manufacturer's model code (for example A1263), not a serial number, batch, or UPC."
)

READER_SCHEMA = {
    "type": "object",
    "properties": {
        "brand": {"type": ["string", "null"]},
        "product": {"type": ["string", "null"], "description": "short product description, e.g. PowerCore 10000 power bank"},
        "model_number": {"type": ["string", "null"]},
        "date_code": {"type": ["string", "null"]},
        "upc": {"type": ["string", "null"]},
        "product_type": {"type": ["string", "null"], "description": "e.g. power bank, earbuds, charger, crib"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "visible_text": {"type": ["string", "null"], "description": "the key printed text you can read, verbatim, short"},
    },
    "required": ["brand", "product", "model_number", "confidence"],
}


def _content(image_bytes, label_text, instruction):
    content = []
    if image_bytes:
        content.append({"image": {"format": image_format(image_bytes), "source": {"bytes": image_bytes}}})
    if label_text:
        content.append({"text": "Label text as typed by the player:\n" + label_text[:4000]})
    content.append({"text": instruction})
    return content


def read_label(image_bytes=None, label_text=None):
    out, model = call_tool(
        READER_MODEL_ID, READER_SYSTEM,
        _content(image_bytes, label_text, "Transcribe this label with the record_testimony tool."),
        "record_testimony", "Record exactly what the label says.", READER_SCHEMA)
    t = {k: _nullify(out.get(k)) for k in ("brand", "product", "model_number", "date_code", "upc", "product_type", "visible_text")}
    conf = str(out.get("confidence") or "low").lower()
    t["confidence"] = conf if conf in ("high", "medium", "low") else "low"
    t["read_by"] = model
    return t


CHECKER_SYSTEM = (
    "You are an independent fact checker. Read ONLY the manufacturer's model number printed on this product label. "
    "Transcribe it exactly as printed. Never guess. If no model number is clearly readable, return null."
)


def read_model_only(image_bytes):
    out, model = call_tool(
        CHECKER_MODEL_ID, CHECKER_SYSTEM,
        _content(image_bytes, None, "Report the model number with the report_model_number tool."),
        "report_model_number", "Report the model number printed on the label.",
        {"type": "object", "properties": {"model_number": {"type": ["string", "null"]}}, "required": ["model_number"]},
        max_tokens=200)
    return _nullify(out.get("model_number")), model


AI_ALONE_SYSTEM = (
    "You are a game show contestant with no internet access and no tools. Answer from memory only."
)


def ai_alone(brand, product, model_number):
    desc = " ".join(x for x in (brand, product, ("model " + model_number) if model_number else None) if x) or "unknown product"
    out, model = call_tool(
        CHECKER_MODEL_ID, AI_ALONE_SYSTEM,
        [{"text": f"Product: {desc}\nFrom memory only, has this product been recalled by the US CPSC? "
                  "Answer recalled or not_recalled plus a one-sentence reason, using the final_answer tool."}],
        "final_answer", "Lock in your answer.",
        {"type": "object", "properties": {
            "answer": {"type": "string", "enum": ["recalled", "not_recalled"]},
            "reason": {"type": "string"}}, "required": ["answer", "reason"]},
        max_tokens=300)
    ans = str(out.get("answer") or "").lower().strip()
    ans = "recalled" if ans == "recalled" else "not_recalled"
    return {"answer": ans, "reason": str(out.get("reason") or "")[:400], "model": model}


def normalize_model(s):
    if not s:
        return ""
    return re.sub(r"[\s\-_./]+", "", str(s).upper())
