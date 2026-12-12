#!/usr/bin/env python3
"""prtg_push_check.py - one-off check of the collector's PRTG heartbeat URL (pi-pm1630).

Reads PRTG_PUSH_URL from the environment (source the collector's EnvironmentFile first),
sends one test result by POST (JSON body) and one by GET (?content=...), and prints the
probe's answers. "Matching Sensors": "1" means the token matches sensor #15221.
Never prints the token - only its length and whether it has stray whitespace/braces.
"""
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request

url = os.environ.get("PRTG_PUSH_URL", "")
if not url:
    sys.exit("PRTG_PUSH_URL not set - source the EnvironmentFile first")
base, tok = url.rsplit("/", 1)
print(f"endpoint {base}/<token>  token length {len(tok)}  whitespace {tok != tok.strip()}  braces {'{' in tok or '}' in tok}")
body = {"prtg": {"text": "manual check", "result": [{"channel": "Readings per minute", "value": 1}]}}
ctx = ssl._create_unverified_context()
for method in ("POST", "GET"):
    if method == "POST":
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    else:
        req = urllib.request.Request(url + "?content=" + urllib.parse.quote(json.dumps(body)))
    try:
        with urllib.request.urlopen(req, timeout=10, context=ctx) as r:
            print(method, r.status, r.read().decode()[:200])
    except Exception as e:
        print(method, "error:", e.__class__.__name__, str(e)[:200])
