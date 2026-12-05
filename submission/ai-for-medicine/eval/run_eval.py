"""CHAKRA voice->draft evaluation vs baselines on fictional scripts.
Usage: python3 run_eval.py scripts_v1.json --base http://127.0.0.1:8080 --out results.json
System outputs come from the running reviewer container over real HTTP
(room -> consent -> start -> /voice-note -> /end-report = unsigned PRELIMINARY draft)."""
import argparse, http.cookiejar, json, re, statistics, time, urllib.error, urllib.parse, urllib.request

ap = argparse.ArgumentParser(); ap.add_argument("scripts"); ap.add_argument("--base", default="http://127.0.0.1:8080"); ap.add_argument("--out", default="results.json")
a = ap.parse_args(); BASE = a.base
JAR = http.cookiejar.CookieJar()
C = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(JAR))

def post(path, data=None, form=False):
    body = (urllib.parse.urlencode(data) if form else json.dumps(data)).encode() if data is not None else b""
    req = urllib.request.Request(BASE + path, body, method="POST", headers={"Origin": BASE,
          "Content-Type": "application/x-www-form-urlencoded" if form else "application/json"})
    while True:
        try:
            with C.open(req, timeout=15) as r:
                return r.read() if form else json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and e.headers.get("Retry-After"):
                e.close(); time.sleep(int(e.headers.get("Retry-After", "60")) + 1); continue
            raise

# ---- baselines (no flags ever) ----
NUM = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
SITE = re.compile(r"rectosigmoid|ileoc(?:e|ae)cal valve|terminal ileum|hepatic flexure|splenic flexure|ascending|descending|transverse|sigmoid|ca?ecum|rectum", re.I)
CANON = {"rectosigmoid": "Rectosigmoid", "ileocecal valve": "Ileocecal valve", "ileocaecal valve": "Ileocecal valve", "terminal ileum": "Terminal ileum",
         "hepatic flexure": "Hepatic flexure", "splenic flexure": "Splenic flexure", "ascending": "Ascending colon", "descending": "Descending colon",
         "transverse": "Transverse colon", "sigmoid": "Sigmoid colon", "cecum": "Cecum", "caecum": "Cecum", "rectum": "Rectum"}
SIZE = re.compile(r"(\d+(?:\.\d+)?|" + "|".join(NUM) + r")\s*(mm|millimet(?:er|re)s?)\b", re.I)
def rule(text, pick):
    s = [CANON[m.group(0).lower()] for m in SITE.finditer(text)]
    z = [float(NUM.get(m.group(1).lower(), m.group(1))) for m in SIZE.finditer(text)]
    return {"site": pick(s) if s else None, "size_mm": pick(z) if z else None, "flag": False}
BASELINES = {"plain_transcript": lambda t: {"site": None, "size_mm": None, "flag": False},
             "rule_first": lambda t: rule(t, lambda l: l[0]),
             "rule_last": lambda t: rule(t, lambda l: l[-1])}

def score(rows):
    n = len(rows); out = {"n_scripts": n}
    for f, g in (("site", "gold_site"), ("size_mm", "gold_size_mm")):
        correct = sum(r["pred"][f] == r[g] for r in rows)
        silent = sum(r["pred"][f] is not None and r["pred"][f] != r[g] and not r["pred"]["flag"] for r in rows)
        omit = sum(r["pred"][f] is None and r[g] is not None and not r["pred"]["flag"] for r in rows)
        out[f] = {"exact_match": correct, "silent_wrong_value": silent, "silent_omission": omit}
    out["both_exact"] = sum(r["pred"]["site"] == r["gold_site"] and r["pred"]["size_mm"] == r["gold_size_mm"] for r in rows)
    out["any_silent_wrong"] = sum(any(r["pred"][f] is not None and r["pred"][f] != r[g] for f, g in (("site","gold_site"),("size_mm","gold_size_mm"))) and not r["pred"]["flag"] for r in rows)
    out["flagged"] = sum(r["pred"]["flag"] for r in rows)
    sf = [r for r in rows if r["should_flag"]]
    out["flag_recall_on_should_flag"] = f'{sum(r["pred"]["flag"] for r in sf)}/{len(sf)}'
    out["flag_on_clean"] = f'{sum(r["pred"]["flag"] for r in rows if not r["should_flag"])}/{n-len(sf)}'
    return out

scripts = json.load(open(a.scripts))["scripts"]
def login():
    # The guest reviewer caps each session at six rooms; start a new guest session every five scripts.
    JAR.clear()
    C.open(urllib.request.Request(BASE + "/login", urllib.parse.urlencode({"guest_id": "guest", "password": "chakra-demo"}).encode(),
           method="POST", headers={"Origin": BASE, "Content-Type": "application/x-www-form-urlencoded"}), timeout=15).read()
sysrows, lat = [], []
for i, s in enumerate(scripts):
    if i % 5 == 0: login()
    path = "/api/v2/rooms/" + post("/api/v2/rooms")["code"]
    post(path + "/patient-consent", {"aware_of_procedure": True, "consent_data_sharing": True})
    post(path + "/doctor-start")
    t0 = time.perf_counter()
    parsed = post(path + "/voice-note", {"transcript": s["text"], "input_source": "manual_text"})["parsed"]
    rep = post(path + "/end-report")["report"]
    dt = time.perf_counter() - t0
    obs = rep["confirmed_observations"][0] if rep["confirmed_observations"] else {}
    assert rep["status"] == "PRELIMINARY" and not rep.get("hitl_approved"), rep.get("status")
    pred = {"site": obs.get("site"), "size_mm": obs.get("size_mm"), "flag": bool(obs.get("needs_review"))}
    lat.append(dt)
    sysrows.append({**s, "pred": pred, "parser": parsed.get("parser_source"), "draft_latency_s": round(dt, 4), "report_status": rep["status"]})
    print(s["id"], pred, f"{dt*1000:.0f} ms", flush=True)

res = {"system": {"metrics": score(sysrows), "median_time_to_unsigned_draft_ms": round(statistics.median(lat) * 1000, 1),
                  "p90_ms": round(sorted(lat)[int(0.9 * len(lat)) - 1] * 1000, 1), "rows": sysrows}}
for name, fn in BASELINES.items():
    rows = [{**s, "pred": fn(s["text"])} for s in scripts]
    res[name] = {"metrics": score(rows), "rows": rows}
bycat = {}
for r in sysrows:
    c = bycat.setdefault(r["cat"], {"n": 0, "both_exact": 0, "flagged": 0, "silent_wrong": 0})
    c["n"] += 1; c["both_exact"] += r["pred"]["site"] == r["gold_site"] and r["pred"]["size_mm"] == r["gold_size_mm"]
    c["flagged"] += r["pred"]["flag"]
    c["silent_wrong"] += any(r["pred"][f] is not None and r["pred"][f] != r[g] for f, g in (("site","gold_site"),("size_mm","gold_size_mm"))) and not r["pred"]["flag"]
res["system"]["by_category"] = bycat
json.dump(res, open(a.out, "w"), indent=1)
print(json.dumps({k: v["metrics"] for k, v in res.items()}, indent=1)); print("median ms", res["system"]["median_time_to_unsigned_draft_ms"]); print(json.dumps(bycat, indent=1))
