"""Recall or Not? Lambda Function URL handler."""
import base64
import datetime
import hashlib
import json
import os
import re
import secrets
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import boto3

import models
import record

ROOT = os.path.dirname(os.path.abspath(__file__))
REGION = os.environ.get("AWS_REGION", "us-west-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "recall-or-not")
MAX_IMAGE = int(3.75 * 1024 * 1024)  # Bedrock Converse per-image limit

_ddb = boto3.client("dynamodb", region_name=REGION)
_polly = boto3.client("polly", region_name=REGION)

CORS = {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "GET,POST,OPTIONS",
    "access-control-allow-headers": "content-type,x-api-key,authorization,mcp-session-id,mcp-protocol-version",
    "access-control-max-age": "86400",
}


class HttpError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


# ---------- helpers ----------

def _resp(status, body, ctype="application/json"):
    headers = dict(CORS)
    headers["content-type"] = ctype
    if ctype == "application/json" and not isinstance(body, str):
        body = json.dumps(body, default=str)
    return {"statusCode": status, "headers": headers, "body": body or ""}


def _read_file(rel):
    for base in (ROOT, os.path.dirname(ROOT)):
        p = os.path.join(base, rel)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return f.read()
    return None


def _json_file(rel, default):
    try:
        s = _read_file(rel)
        return json.loads(s) if s else default
    except Exception:
        return default


def _body(event):
    raw = event.get("body") or ""
    if event.get("isBase64Encoded") and raw:
        raw = base64.b64decode(raw).decode("utf-8", "replace")
    if not raw:
        return {}
    try:
        d = json.loads(raw)
    except Exception:
        raise HttpError(400, "That request body was not valid JSON.")
    if not isinstance(d, dict):
        raise HttpError(400, "Please send a JSON object.")
    return d


def _today():
    return record.pt_today()


def _pretty_date(iso):
    try:
        d = datetime.date.fromisoformat(str(iso)[:10])
        return d.strftime("%B ") + str(d.day) + d.strftime(", %Y")
    except Exception:
        return str(iso or "")


def _decode_image(b64):
    if not b64:
        return None
    b64 = str(b64)
    if b64.startswith("data:"):
        b64 = b64.split(",", 1)[-1]
    if len(b64) > MAX_IMAGE * 4 // 3 + 1024:
        raise HttpError(413, "That photo is a bit large. Please use a photo under 3.75 MB (a close-up of the label works best).")
    try:
        data = base64.b64decode(b64 + "=" * (-len(b64) % 4))
    except Exception:
        raise HttpError(400, "We could not read that image. Please send it as base64 without a data: prefix.")
    if len(data) > MAX_IMAGE:
        raise HttpError(413, "That photo is a bit large. Please use a photo under 3.75 MB (a close-up of the label works best).")
    if len(data) < 100:
        raise HttpError(400, "That image looks empty. Please try another photo.")
    return data


# ---------- host line and voice ----------

def _hazard_short(match):
    m = re.search(r"Due to (?:Risk of )?(.+?)(?:;|$)", match.get("title") or "", re.I)
    if m:
        return m.group(1).strip().rstrip(".").capitalize()
    return "See the recall notice for the hazard"


def _remedy_line(match):
    opts = " ".join(match.get("remedy_options") or []).lower() + " " + (match.get("remedy") or "").lower()
    if "replace" in opts:
        return "A free replacement is waiting for you."
    if "refund" in opts:
        return "A refund is waiting for you."
    if "repair" in opts:
        return "A free repair is waiting for you."
    return "The recall notice explains your remedy."


def host_line(rec, ai, you):
    v = rec["verdict"]
    if v == "RECALLED":
        m = rec["match"]
        line = (f"The record says... RECALLED. {_pretty_date(m.get('date'))}. "
                f"{_hazard_short(m)}. {_remedy_line(m)}")
    elif v == "NO_RECALL_FOUND":
        line = (f"The record says... no recall found in the CPSC record as of {_pretty_date(rec['as_of'])}. "
                "Check the maker's site too.")
    elif v == "OBJECTION":
        return ("Objection! Our two readers saw different model numbers. "
                "No ruling today. Bring us a close-up of the label and we will try again.")
    else:
        return ("The record needs a model number to rule. "
                "Try a sharper close-up of the label, usually on the back or bottom.")
    if ai:
        said = "recalled" if ai.get("answer") == "recalled" else "not recalled"
        line += f" The AI alone said {said}. " + ("Point to the AI." if ai.get("right") else "Point to the record.")
    if you and you.get("right") is not None:
        line += " And you got it right. Nicely done!" if you["right"] else " You will get the next one."
    return line


def speak(text):
    for engine in ("generative", "neural"):
        try:
            r = _polly.synthesize_speech(Text=text[:2900], VoiceId="Matthew", Engine=engine, OutputFormat="mp3")
            return base64.b64encode(r["AudioStream"].read()).decode("ascii"), engine
        except Exception as e:
            print(json.dumps({"warn": "polly_failed", "engine": engine, "error": str(e)[:200]}))
    return None, None


# ---------- pipeline ----------

def _timed(fn, *a):
    t = time.time()
    try:
        return fn(*a), None, int((time.time() - t) * 1000)
    except Exception as e:
        return None, e, int((time.time() - t) * 1000)


def resolve_input(body):
    image = _decode_image(body.get("image_b64"))
    label_text = (body.get("label_text") or "").strip()[:4000] or None
    preset = None
    if body.get("preset_id"):
        presets = _json_file("data/presets.json", [])
        if isinstance(presets, dict):
            presets = presets.get("presets", [])
        preset = next((p for p in presets if isinstance(p, dict) and str(p.get("id")) == str(body["preset_id"])), None)
        if not preset:
            raise HttpError(404, "We could not find that preset. Please pick another one.")
        label_text = preset.get("label_text") or label_text
        # Presets ship a photo of the printed label, so Claude Sonnet 4.6 reads the fine print with vision.
        label_png = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "labels", f"{preset.get('id')}.png")
        if not image and os.path.exists(label_png):
            with open(label_png, "rb") as f:
                image = f.read()
            label_text = None
    if not image and not label_text:
        raise HttpError(400, "Please send a photo (image_b64), typed label text (label_text), or a preset_id.")
    return image, label_text, preset


def _emf(out, chaos):
    """CloudWatch Embedded Metric Format: one log line becomes custom metrics, no extra API calls."""
    t = out.get("timings_ms", {})
    rec = out.get("record", {})
    print(json.dumps({
        "_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
            "Namespace": "RecallOrNot", "Dimensions": [["Verdict"], []],
            "Metrics": [{"Name": n, "Unit": u} for n, u in (
                ("TotalMs", "Milliseconds"), ("ReadMs", "Milliseconds"), ("RecordMs", "Milliseconds"),
                ("AiAloneMs", "Milliseconds"), ("VoiceMs", "Milliseconds"), ("Games", "Count"),
                ("Failovers", "Count"), ("CachedRecord", "Count"), ("AiAloneRight", "Count"))]}]},
        "Verdict": rec.get("verdict", "NONE"),
        "TotalMs": t.get("total", 0), "ReadMs": t.get("read", 0), "RecordMs": t.get("record", 0),
        "AiAloneMs": t.get("ai_alone", 0), "VoiceMs": t.get("voice", 0), "Games": 1,
        "Failovers": len(models.FAILOVERS), "CachedRecord": 1 if rec.get("source") == "cached" else 0,
        "AiAloneRight": 1 if (out.get("ai_alone") or {}).get("right") else 0,
        "chaos": sorted(chaos)}))


def run_pipeline(image, label_text, guess=None, with_audio=True, chaos=None):
    chaos = {c for c in (chaos or []) if c in ("bedrock", "cpsc")}
    models.CHAOS.clear(); models.CHAOS.update(chaos)
    record.CHAOS.clear(); record.CHAOS.update(chaos)
    models.FAILOVERS.clear()
    try:
        out = _run_pipeline(image, label_text, guess, with_audio)
    finally:
        models.CHAOS.clear(); record.CHAOS.clear()
    out["resilience"] = {
        "chaos": sorted(chaos),
        "failovers": list(models.FAILOVERS),
        "answered_by": {"reader": (out.get("testimony") or {}).get("read_by"),
                        "cross_exam": (out.get("cross_exam") or {}).get("read_by"),
                        "ai_alone": (out.get("ai_alone") or {}).get("model")},
        "record_source": (out.get("record") or {}).get("source"),
        "summary": ("Everything answered on the first try." if not models.FAILOVERS and (out.get("record") or {}).get("source") == "live"
                    else "Backups took over: " + ", ".join(
                        ([f"{len(models.FAILOVERS)} model call(s) moved to the next model in the failover chain"] if models.FAILOVERS else [])
                        + (["the record answered from the cached CPSC snapshot"] if (out.get("record") or {}).get("source") == "cached" else []))
                    + ". The round still finished."),
    }
    _emf(out, chaos)
    return out


def _run_pipeline(image, label_text, guess=None, with_audio=True):
    t0 = time.time()
    timings = {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        f_read = ex.submit(_timed, models.read_label, image, label_text)
        f_cross = ex.submit(_timed, models.read_model_only, image) if image else None
        testimony, err, timings["read"] = f_read.result()
        if err:
            print(json.dumps({"error": "reader_failed", "detail": str(err)[:300]}))
            raise HttpError(503, "Our label reader is busy right now. Please try again in a moment.")

        f_ai = ex.submit(_timed, models.ai_alone, testimony.get("brand"), testimony.get("product"), testimony.get("model_number"))
        f_rec = ex.submit(_timed, record.lookup, testimony.get("brand"), testimony.get("model_number"), testimony.get("product"))

        if f_cross:
            cres, cerr, timings["cross_exam"] = f_cross.result()
            if cerr or cres is None:
                cross = {"model_number": None, "agrees": True, "read_by": None, "note": "checker unavailable"}
            else:
                cm, cmodel = cres
                a, b = models.normalize_model(testimony.get("model_number")), models.normalize_model(cm)
                agrees = not (a and b and a != b)
                cross = {"model_number": cm, "agrees": agrees, "read_by": cmodel}
                if not b:
                    cross["note"] = "checker could not read a model number"
        else:
            timings["cross_exam"] = 0
            cross = {"model_number": testimony.get("model_number"), "agrees": True, "read_by": None,
                     "note": "skipped for typed label text"}

        rec, rerr, timings["record"] = f_rec.result()
        if rerr:
            print(json.dumps({"error": "record_failed", "detail": str(rerr)[:300]}))
            rec = {"verdict": "NO_RECALL_FOUND", "as_of": _today().isoformat(), "match": None,
                   "candidates_checked": 0, "query": testimony.get("brand") or "", "source": "unavailable",
                   "related_recalls": []}
        ai, aerr, timings["ai_alone"] = f_ai.result()
        if aerr:
            ai = {"answer": None, "reason": "The AI contestant could not answer this round.", "model": None}

    if not cross["agrees"] and rec["verdict"] != "UNREADABLE":
        rec["verdict"] = "OBJECTION"
        if rec.get("match"):
            rec["possible_match"] = rec["match"]
            rec["match"] = None

    decisive = rec["verdict"] in ("RECALLED", "NO_RECALL_FOUND")
    truth = rec["verdict"] == "RECALLED"
    ai["right"] = (ai.get("answer") == "recalled") == truth if decisive and ai.get("answer") else None
    g = (guess or "").lower().strip() or None
    if g not in ("recalled", "not_recalled"):
        g = None
    you = {"guess": g, "right": ((g == "recalled") == truth) if (g and decisive) else None}

    line = host_line(rec, ai, you)
    out = {
        "id": "g_" + uuid.uuid4().hex[:10],
        "testimony": testimony,
        "cross_exam": cross,
        "ai_alone": ai,
        "record": rec,
        "you": you,
        "host_line": line,
        "timings_ms": timings,
    }
    if with_audio:
        t = time.time()
        audio, engine = speak(line)
        timings["voice"] = int((time.time() - t) * 1000)
        out["audio_b64"] = audio
        out["voice_engine"] = engine
    timings["total"] = int((time.time() - t0) * 1000)
    return out


# ---------- DynamoDB ----------

SCORE_FIELDS = ("you_right", "you_played", "ai_right", "ai_played", "record_right", "record_played", "games")


def _score_shape(item):
    def n(k):
        try:
            return int((item or {}).get(k, {}).get("N", 0))
        except Exception:
            return 0
    return {"you": {"right": n("you_right"), "played": n("you_played")},
            "ai": {"right": n("ai_right"), "played": n("ai_played")},
            "record": {"right": n("record_right"), "played": n("record_played")},
            "games": n("games")}


def get_scoreboard():
    try:
        r = _ddb.get_item(TableName=TABLE_NAME, Key={"pk": {"S": "scoreboard"}})
        return _score_shape(r.get("Item"))
    except Exception as e:
        print(json.dumps({"warn": "scoreboard_read_failed", "error": str(e)[:200]}))
        return _score_shape(None)


def save_game(result):
    rec, ai, you = result["record"], result["ai_alone"], result["you"]
    decisive = rec["verdict"] in ("RECALLED", "NO_RECALL_FOUND")
    inc = {"games": 1}
    if decisive:
        inc["record_played"] = 1
        inc["record_right"] = 1
        if ai.get("right") is not None:
            inc["ai_played"] = 1
            inc["ai_right"] = 1 if ai["right"] else 0
        if you.get("right") is not None:
            inc["you_played"] = 1
            inc["you_right"] = 1 if you["right"] else 0
    try:
        slim = {k: v for k, v in result.items() if k != "audio_b64"}
        _ddb.put_item(TableName=TABLE_NAME, Item={
            "pk": {"S": "game#" + result["id"]},
            "verdict": {"S": rec["verdict"]},
            "created": {"S": datetime.datetime.now(datetime.timezone.utc).isoformat()},
            "data": {"S": json.dumps(slim, default=str)[:350000]},
        })
    except Exception as e:
        print(json.dumps({"warn": "game_save_failed", "error": str(e)[:200]}))
    try:
        names = {f"#{k}": k for k in inc}
        vals = {f":{k}": {"N": str(v)} for k, v in inc.items()}
        r = _ddb.update_item(TableName=TABLE_NAME, Key={"pk": {"S": "scoreboard"}},
                             UpdateExpression="ADD " + ", ".join(f"#{k} :{k}" for k in inc),
                             ExpressionAttributeNames=names, ExpressionAttributeValues=vals,
                             ReturnValues="ALL_NEW")
        return _score_shape(r.get("Attributes"))
    except Exception as e:
        print(json.dumps({"warn": "scoreboard_update_failed", "error": str(e)[:200]}))
        return get_scoreboard()


def _hash(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def create_key(name):
    key = "ron_" + secrets.token_urlsafe(24)
    _ddb.put_item(TableName=TABLE_NAME, Item={
        "pk": {"S": "key#" + _hash(key)},
        "name": {"S": (name or "anonymous")[:80]},
        "created": {"S": datetime.datetime.now(datetime.timezone.utc).isoformat()},
    })
    return key


def key_valid(key):
    if not key or not key.startswith("ron_"):
        return False
    try:
        r = _ddb.get_item(TableName=TABLE_NAME, Key={"pk": {"S": "key#" + _hash(key)}})
        return "Item" in r
    except Exception:
        return False


# ---------- MCP ----------

MCP_TOOL = {
    "name": "check_recall",
    "description": ("Check a consumer product label against the live US CPSC recall database. "
                    "Claude Sonnet 4.6 reads the label, Claude Haiku 4.5 cross-checks the model number, "
                    "and code matches brand plus model number against saferproducts.gov. "
                    "Returns verdict RECALLED, NO_RECALL_FOUND, OBJECTION or UNREADABLE with the recall details."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "label_text": {"type": "string", "description": "Text printed on the label, e.g. 'Anker PowerCore 10000 Model A1263'"},
            "image_b64": {"type": "string", "description": "Base64 JPEG or PNG photo of the label (no data: prefix)"},
        },
    },
}


def handle_mcp(body):
    if isinstance(body, list):
        return _resp(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Batch requests are not supported."}})
    method, rid = body.get("method"), body.get("id")
    if rid is None and (method or "").startswith("notifications/"):
        return _resp(202, "", "application/json")
    if rid is None and method != "initialize":
        return _resp(202, "", "application/json")

    def ok(result):
        return _resp(200, {"jsonrpc": "2.0", "id": rid, "result": result})

    def err(code, msg):
        return _resp(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}})

    if method == "initialize":
        return ok({"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                   "serverInfo": {"name": "recall-or-not", "version": "1.0.0"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": [MCP_TOOL]})
    if method == "tools/call":
        params = body.get("params") or {}
        if params.get("name") != "check_recall":
            return err(-32602, "Unknown tool. Use check_recall.")
        args = params.get("arguments") or {}
        try:
            image, label_text, _ = resolve_input(args)
            res = run_pipeline(image, label_text, None, with_audio=False)
            res.pop("you", None)
            return ok({"content": [{"type": "text", "text": json.dumps(res, default=str)}], "isError": False})
        except HttpError as e:
            return ok({"content": [{"type": "text", "text": e.msg}], "isError": True})
        except Exception as e:
            print(json.dumps({"error": "mcp_call_failed", "detail": str(e)[:300]}))
            return ok({"content": [{"type": "text", "text": "The check could not finish. Please try again."}], "isError": True})
    return err(-32601, "Method not found.")


# ---------- router ----------

FALLBACK_HTML = ("<!doctype html><html><head><meta charset='utf-8'><title>Recall or Not?</title></head>"
                 "<body style='font-family:system-ui;padding:24px'><h1>Recall or Not?</h1>"
                 "<p>The game page is loading soon. The API is live at /api/health.</p></body></html>")


def route(event):
    http = (event.get("requestContext") or {}).get("http") or {}
    method = (http.get("method") or event.get("httpMethod") or "GET").upper()
    path = (event.get("rawPath") or event.get("path") or "/").rstrip("/") or "/"
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    log = {"route": f"{method} {path}"}

    if method == "OPTIONS":
        return _resp(204, ""), log

    if method == "GET":
        if path in ("/", "/index.html"):
            return _resp(200, _read_file("web/index.html") or FALLBACK_HTML, "text/html; charset=utf-8"), log
        if path == "/api/health":
            return _resp(200, {"ok": True, "region": REGION, "models": {
                "reader": models.READER_MODEL_ID, "checker": models.CHECKER_MODEL_ID, "ai_alone": models.CHECKER_MODEL_ID,
                "backups": models.BACKUP_MODEL_IDS, "voice": "Amazon Polly Matthew (generative)"},
                "record": "https://www.saferproducts.gov/RestWebServices/Recall", "table": TABLE_NAME}), log
        if path == "/api/presets":
            return _resp(200, _json_file("data/presets.json", [])), log
        if path == "/api/bench":
            return _resp(200, _json_file("data/bench.json", {})), log
        if path == "/api/scoreboard":
            return _resp(200, get_scoreboard()), log
        m = re.fullmatch(r"/labels/([a-z0-9-]+)\.png", path)
        if m:
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "labels", m.group(1) + ".png")
            if os.path.exists(p):
                with open(p, "rb") as f:
                    h = dict(CORS)
                    h.update({"content-type": "image/png", "cache-control": "public, max-age=3600"})
                    return {"statusCode": 200, "headers": h, "body": base64.b64encode(f.read()).decode("ascii"),
                            "isBase64Encoded": True}, log
        if path == "/mcp":
            return _resp(405, {"error": "This MCP server is stateless. Please POST JSON-RPC to /mcp."}), log
        raise HttpError(404, "That page does not exist. Try / or /api/health.")

    if method == "POST":
        body = _body(event)
        if path == "/api/play":
            image, label_text, preset = resolve_input(body)
            res = run_pipeline(image, label_text, body.get("guess"), with_audio=True, chaos=body.get("chaos"))
            if preset:
                res["preset"] = {"id": preset.get("id"), "title": preset.get("title"), "image_url": preset.get("image_url"),
                                 "label_image": f"/labels/{preset.get('id')}.png" if image else None}
            res["scoreboard"] = save_game(res)
            log.update(verdict=res["record"]["verdict"], timings=res["timings_ms"])
            return _resp(200, res), log
        if path == "/v1/check":
            if not key_valid(headers.get("x-api-key", "")):
                raise HttpError(401, "Please send a valid API key in the x-api-key header. Get one free with POST /api/keys.")
            image, label_text, _ = resolve_input(body)
            res = run_pipeline(image, label_text, None, with_audio=False)
            res.pop("you", None)
            log.update(verdict=res["record"]["verdict"], timings=res["timings_ms"])
            return _resp(200, res), log
        if path == "/api/keys":
            try:
                key = create_key(str(body.get("name") or ""))
            except Exception as e:
                print(json.dumps({"error": "key_create_failed", "detail": str(e)[:300]}))
                raise HttpError(503, "We could not create a key right now. Please try again.")
            return _resp(200, {"api_key": key, "note": "Save this key now. We only store a hash of it."}), log
        if path == "/mcp":
            log["mcp_method"] = body.get("method")
            return handle_mcp(body), log
        raise HttpError(404, "That endpoint does not exist. See /api/health.")

    raise HttpError(405, "That method is not supported here.")


def handler(event, context):
    t = time.time()
    log = {"route": "?"}
    try:
        resp, log = route(event or {})
    except HttpError as e:
        resp = _resp(e.status, {"error": e.msg})
        log["status"] = e.status
    except Exception as e:
        print(json.dumps({"error": "unhandled", "detail": str(e)[:500]}))
        resp = _resp(500, {"error": "Something went sideways on our side. Please try again in a moment."})
    log["status"] = resp["statusCode"]
    log["ms"] = int((time.time() - t) * 1000)
    print(json.dumps(log, default=str))
    return resp
