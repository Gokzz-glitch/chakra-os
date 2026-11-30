"""Drive the Dockerized guest report workflow over real HTTP, using fictional text only."""
import http.cookiejar
import json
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
    with CLIENT.open(request, timeout=10) as response:
        assert response.status == 200
        return response.read() if form else json.load(response)

assert b"Try the guest workflow" in post("/login", {"guest_id": "guest", "password": "chakra-demo"}, form=True)

def report_with_note(note, site=None, size=None, review=False, total=None):
    path = "/api/v2/rooms/" + post("/api/v2/rooms")["code"]
    post(path + "/patient-consent", {"aware_of_procedure": True, "consent_data_sharing": True})
    post(path + "/doctor-start")
    if note:
        parsed = post(path + "/voice-note", {"transcript": note, "input_source": "manual_text"})["parsed"]
        assert parsed["suspected_size_mm"] == size and parsed["suspected_location"] == site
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

report_with_note("8 millimetres in the sigmoid", "Sigmoid colon", 8)
report_with_note("BBPS right 2 transverse 3 left 2; 8 millimeters observation in sigmoid.", "Sigmoid colon", 8, total=7)
report_with_note("11 mm observation in descending colon", "Descending colon", 11)
report_with_note("An 8 millimeter lesion in sigmoid, correction, 16 millimeters.", review=True)
report_with_note(None)
