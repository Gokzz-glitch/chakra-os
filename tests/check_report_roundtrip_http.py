"""Drive the Dockerized guest report workflow over real HTTP, using fictional text only."""
import http.cookiejar
import json
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8080"
COOKIES = http.cookiejar.CookieJar()
CLIENT = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPCookieProcessor(COOKIES))

def post(path, data=None, form=False):
    content_type = "application/x-www-form-urlencoded" if form else "application/json"
    body = (urllib.parse.urlencode(data) if form else json.dumps(data)).encode() if data is not None else b""
    request = urllib.request.Request(BASE + path, body, method="POST",
                                     headers={"Origin": BASE, "Content-Type": content_type})
    # The guest traverses the normal per-client rate gate. Honor its advertised
    # delay rather than changing the application limit for this boundary test.
    for attempt in range(2):
        try:
            with CLIENT.open(request, timeout=10) as response:
                assert response.status == 200
                return response.read() if form else json.load(response)
        except urllib.error.HTTPError as error:
            retry = error.headers.get("Retry-After")
            if attempt or error.code != 429 or retry != "60":
                raise
            error.close()
            print("Waiting for the normal AI endpoint rate window", flush=True)
            time.sleep(int(retry) + 1)

def login():
    COOKIES.clear()
    assert b"Try the guest workflow" in post("/login", {"guest_id": "guest", "password": "chakra-demo"}, form=True)

def start_case():
    path = "/api/v2/rooms/" + post("/api/v2/rooms")["code"]
    post(path + "/patient-consent", {"aware_of_procedure": True, "consent_data_sharing": True})
    post(path + "/doctor-start")
    return path

def save(path, note, clarify=None):
    req = {"transcript": note, "input_source": "manual_text"}
    if clarify:
        req["clarify_observation_id"] = clarify
    return post(path + "/voice-note", req)["parsed"]

def rejected(status, action):
    try:
        action()
    except urllib.error.HTTPError as error:
        assert error.code == status, error
    else:
        raise AssertionError(f"Expected HTTP {status}")

def report_with_note(note, site=None, size=None, review=False, total=None):
    path = start_case()
    if note:
        parsed = save(path, note)
        assert parsed["suspected_size_mm"] == size and parsed["suspected_location"] == site
        assert parsed.get("observation_needs_review", False) is review
    data = post(path + "/end-report")
    report = data["report"]
    assert data["findings"] == []
    assert report["status"] == "PRELIMINARY" and report["pathology_status"] == "PENDING_HISTOPATHOLOGY"
    assert report["bbps"]["total"] == total
    assert report["confirmed_observations"] == ([] if not note else [{
        "text": note, "site": site, "size_mm": size, "input_source": "manual_text",
        "parser": "local_regex", "needs_review": review,
    }])
    assert post(path + "/end-report")["report"] == report
    print("Verified:", note or "no note (no observation carried over)")

login()
report_with_note("8 millimetres in the sigmoid", "Sigmoid colon", 8)
report_with_note("BBPS right 2 transverse 3 left 2; 8 millimeters observation in sigmoid.", "Sigmoid colon", 8, total=7)
report_with_note("11 mm observation in descending colon", "Descending colon", 11)
report_with_note("An 8 millimeter lesion in sigmoid, correction, 16 millimeters.", review=True)
report_with_note(None)

login()
report_with_note("8 mm lesion in sigmoid, actually 16 mm.", review=True)
report_with_note("8 mm lesion in sigmoid, sorry, 16 mm.", review=True)
report_with_note("8 mm lesion in sigmoid; revised reading 16 mm.", review=True)
report_with_note("8 mm lesion in sigmoid; revised reading 1.6 cm.", review=True)

path = start_case()
original = save(path, "8 millimetres in the sigmoid")
ambiguous = save(path, "11 mm observation descending, sorry, 12 mm.")
followup = save(path, "Correction to 16 mm.")
assert followup["observation_needs_review"] and followup["observation_followup"]
assert followup["suspected_size_mm"] is None and followup["suspected_location"] is None
rejected(409, lambda: save(path, "16 mm in the sigmoid", original["observation_id"]))
rejected(409, lambda: save(path, "16 mm in the sigmoid", followup["observation_id"]))
other_room = start_case()
rejected(409, lambda: save(other_room, "16 mm in the sigmoid", ambiguous["observation_id"]))
rejected(422, lambda: save(path, "different size", ambiguous["observation_id"]))
clarified = save(path, "12 mm in descending colon", ambiguous["observation_id"])
assert clarified["observation_clarified"]
rejected(409, lambda: save(path, "14 mm in descending colon", ambiguous["observation_id"]))
rows = post(path + "/end-report")["report"]["confirmed_observations"]
assert len(rows) == 3 and rows[0]["size_mm"] == 8
assert rows[1]["text"] == "12 mm in descending colon" and rows[1]["size_mm"] == 12
assert rows[1]["reviewed_wording"] == "11 mm observation descending, sorry, 12 mm."
assert rows[2]["needs_review"] and rows[2]["followup"] and rows[2]["size_mm"] is None
print("Verified clarification retains source wording, room boundaries, and leaves earlier notes unchanged")

login()
path = start_case()
for number in range(100):
    save(path, "Synthetic training note " + str(number))
rejected(409, lambda: save(path, "Note past the room limit"))
rows = post(path + "/end-report")["report"]["confirmed_observations"]
assert len(rows) == 100 and rows[-1]["text"] == "Synthetic training note 99"
print("Verified every accepted note is reported at the exact 100-note boundary")
