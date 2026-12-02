"""The Record: live CPSC recall lookup and matching. Pure code, no model decides."""
import datetime
import json
import os
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://www.saferproducts.gov/RestWebServices/Recall"
ROOT = os.path.dirname(os.path.abspath(__file__))
_CACHE = {}  # url -> (ts, list)
_CACHE_TTL = 3600
_STOP = {"the", "and", "with", "for", "power", "bank", "banks", "model", "of", "a", "an", "in", "by", "new", "pro", "mini"}


def pt_today():
    """Date in US Pacific time (the event's local date); falls back to UTC-8."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("America/Los_Angeles")).date()
    except Exception:
        return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=8)).date()


def normalize(s):
    return re.sub(r"[\s\-_./]+", "", str(s or "").upper())


CHAOS = set()  # "cpsc": the live recall API is taken offline on purpose (Break it on purpose mode)


def _fetch(params):
    if "cpsc" in CHAOS:
        raise TimeoutError("CPSC API offline (injected by Break it on purpose)")
    url = API + "?" + urllib.parse.urlencode(dict(format="json", **params))
    hit = _CACHE.get(url)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1], "live"
    last = None
    for _ in range(2):  # one retry
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "recall-or-not/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=6) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            if not isinstance(data, list):
                data = []
            _CACHE[url] = (time.time(), data)
            return data, "live"
        except Exception as e:
            last = e
    raise RuntimeError(str(last))


def load_json(rel, default=None):
    for base in (ROOT, os.path.dirname(ROOT)):
        p = os.path.join(base, rel)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return default


def _cached_file():
    try:
        d = load_json("data/cpsc_cache.json")
    except Exception:
        return []
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        if isinstance(d.get("recalls"), list):
            return d["recalls"]
        out = []
        for v in d.values():
            if isinstance(v, list):
                out.extend(x for x in v if isinstance(x, dict))
        return out
    return []


def _names(lst, key="Name"):
    return " ".join(str(x.get(key) or "") for x in (lst or []) if isinstance(x, dict))


def recall_text(r):
    parts = [r.get("Title"), r.get("Description"), _names(r.get("Manufacturers")), _names(r.get("Retailers")),
             _names(r.get("Importers")), _names(r.get("Distributors"))]
    for p in r.get("Products") or []:
        if isinstance(p, dict):
            parts += [p.get("Name"), p.get("Description"), p.get("Model")]
    return " ".join(str(x) for x in parts if x)


def _brand_match(brand, r):
    b = (brand or "").lower().strip()
    if not b:
        return False
    hay = " ".join([str(r.get("Title") or ""), _names(r.get("Manufacturers")),
                    " ".join(str((p or {}).get("Name") or "") for p in (r.get("Products") or []))]).lower()
    return re.search(r"(?<![a-z0-9])" + re.escape(b) + r"(?![a-z0-9])", hay) is not None


def _maker_match(brand, r):
    """Stricter test for 'related recalls': the brand must be the maker, or lead a product name or the title."""
    b = (brand or "").lower().strip()
    if not b:
        return False
    pat = r"(?<![a-z0-9])" + re.escape(b) + r"(?![a-z0-9])"
    if re.search(pat, _names(r.get("Manufacturers")).lower()):
        return True
    heads = [str(r.get("Title") or "")] + [str((p or {}).get("Name") or "") for p in (r.get("Products") or [])]
    return any(re.match(r"\s*" + pat, h.lower()) for h in heads)


def _model_variants(model):
    n = normalize(model)
    out = [n] if n else []
    base = re.sub(r"[A-Z]+$", "", n)
    if base != n and len(base) >= 4 and re.search(r"\d", base):
        out.append(base)
    return out


def _model_match(model, text):
    up = text.upper()
    tokens = set(re.sub(r"[^A-Z0-9]+", " ", re.sub(r"(?<=[A-Z0-9])[-./](?=[A-Z0-9])", "", up)).split())
    squashed = normalize(re.sub(r"[^A-Z0-9\s\-_./]", " ", up))
    for v in _model_variants(model):
        if len(v) < 3 or not re.search(r"\d", v):
            continue
        if v in tokens:
            return v
        if len(v) >= 5 and v in squashed:
            return v
    return None


def _date(s):
    return str(s or "")[:10]


def _first(lst, key):
    for x in lst or []:
        if isinstance(x, dict) and x.get(key):
            return x[key]
    return None


def _match_obj(r, matched_on):
    remedy_opts = [str(x.get("Option")) for x in (r.get("RemedyOptions") or []) if isinstance(x, dict) and x.get("Option")]
    prods = r.get("Products") or [{}]
    return {
        "recall_number": r.get("RecallNumber"),
        "title": r.get("Title"),
        "date": _date(r.get("RecallDate")),
        "hazard": _first(r.get("Hazards"), "Name"),
        "remedy": _first(r.get("Remedies"), "Name") or ", ".join(remedy_opts) or None,
        "remedy_options": remedy_opts,
        "url": r.get("URL"),
        "image": _first(r.get("Images"), "URL"),
        "units": (prods[0] or {}).get("NumberOfUnits") if prods else None,
        "matched_on": matched_on,
    }


def gather(brand, product, model):
    """Query the live CPSC API (brand title search + product name searches). Returns (recalls, source, query)."""
    queries = []
    if brand:
        queries.append({"RecallTitle": brand})
    if model and len(normalize(model)) >= 4:
        queries.append({"ProductName": model})
    words = [w for w in re.findall(r"[A-Za-z0-9]+", product or "") if w.lower() not in _STOP and len(w) > 2
             and (not brand or w.lower() != brand.lower())]
    if words:
        queries.append({"ProductName": " ".join(words[:2])})
    if not queries:
        return [], "live", ""
    query_label = " | ".join(list(q.values())[0] for q in queries)
    results, ok = [], 0
    with ThreadPoolExecutor(max_workers=len(queries)) as ex:
        futs = [ex.submit(_fetch, q) for q in queries]
        for f in futs:
            try:
                data, _ = f.result()
                results.extend(data)
                ok += 1
            except Exception as e:
                print(json.dumps({"warn": "cpsc_fetch_failed", "error": str(e)[:200]}))
    source = "live"
    if ok == 0:
        results = _cached_file()
        source = "cached"
    seen, uniq = set(), []
    for r in results:
        if not isinstance(r, dict):
            continue
        k = r.get("RecallNumber") or r.get("RecallID") or r.get("Title")
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    return uniq, source, query_label


def lookup(brand, model, product=None, as_of=None):
    """Decide the record verdict in code. Returns the contract "record" dict."""
    as_of = as_of or pt_today().isoformat()
    rec = {"verdict": "NO_RECALL_FOUND", "as_of": as_of, "match": None, "candidates_checked": 0,
           "query": brand or product or "", "source": "live", "related_recalls": []}
    if not normalize(model):
        rec["verdict"] = "UNREADABLE"
    try:
        recalls, source, q = gather(brand, product, model)
    except Exception as e:
        print(json.dumps({"warn": "cpsc_gather_failed", "error": str(e)[:200]}))
        recalls, source, q = _cached_file(), "cached", brand or ""
    rec["source"], rec["query"], rec["candidates_checked"] = source, q, len(recalls)
    related = []
    for r in sorted(recalls, key=lambda x: str(x.get("RecallDate") or ""), reverse=True):
        if not _brand_match(brand, r):
            continue
        if _maker_match(brand, r):
            related.append(r)
        if rec["verdict"] == "UNREADABLE" or rec["match"]:
            continue
        hit = _model_match(model, recall_text(r))
        if hit:
            rec["verdict"] = "RECALLED"
            rec["match"] = _match_obj(r, ["brand " + brand, "model " + hit])
    if not rec["match"]:
        rec["related_recalls"] = [{"recall_number": r.get("RecallNumber"), "title": r.get("Title"),
                                   "date": _date(r.get("RecallDate")), "url": r.get("URL")} for r in related[:3]]
    return rec
