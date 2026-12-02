"""Local smoke tests: python app/test_record.py [--full]"""
import json
import sys

import record

r = record.lookup("Anker", "A1263", "PowerCore 10000 power bank")
print("A1263:", r["verdict"], r["match"] and r["match"]["recall_number"], r["candidates_checked"], r["source"])
assert r["verdict"] == "RECALLED" and r["match"]["recall_number"] == "25338", r

r = record.lookup("Anker", "A1647", "Power Bank")
print("A1647:", r["verdict"], r["match"] and r["match"]["recall_number"])
assert r["verdict"] == "RECALLED" and r["match"]["recall_number"] == "25011", r

r = record.lookup("Anker", "A2633", "Nano charger")
print("A2633:", r["verdict"], [x["title"][:50] for x in r["related_recalls"]])
assert r["verdict"] == "NO_RECALL_FOUND", r

r = record.lookup("Anker", None, "power bank")
assert r["verdict"] == "UNREADABLE", r
print("record tests passed")

if "--full" in sys.argv:
    import handler
    for body in ({"label_text": "Anker PowerCore 10000 Model A1263", "guess": "recalled"},):
        ev = {"requestContext": {"http": {"method": "POST"}}, "rawPath": "/api/play",
              "body": json.dumps(body), "isBase64Encoded": False, "headers": {}}
        resp = handler.handler(ev, None)
        d = json.loads(resp["body"])
        audio = d.pop("audio_b64", None)
        print(resp["statusCode"], json.dumps(d, indent=1)[:3000])
        print("audio bytes(b64):", len(audio or ""))
