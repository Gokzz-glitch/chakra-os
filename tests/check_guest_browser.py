"""Actual Chromium E2E for the local guest reviewer; no browser API mocks."""
import json
import os
import re
from pathlib import Path
from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("CHAKRA_GUEST_URL", "http://127.0.0.1:8782")
chromium = os.environ.get("CHAKRA_CHROMIUM")
trace = []

def check_brand(page, toggle=False):
    mark = page.locator("img.chakra-logo")
    expect(mark).to_be_visible()
    expect(mark).to_have_js_property("naturalWidth", 500)
    assert mark.bounding_box()["width"] == 38
    expect(page.locator("link[rel=icon]")).to_have_attribute("href", "/logo.png")
    if toggle:
        theme = page.locator("#themeToggle")
        before = page.locator("html").evaluate("el => el.classList.contains('dark')")
        light = "rgb(250, 247, 239)"
        dark = "rgb(24, 36, 46)"
        expect(mark).to_have_css("background-color", dark if before else light)
        theme.click()
        expect(mark).to_have_css("background-color", light if before else dark)
        assert mark.bounding_box()["width"] == 38
        theme.click()
        expect(mark).to_have_css("background-color", dark if before else light)


with sync_playwright() as p:
    options = {"args": ["--disable-gpu"]}
    if chromium:
        options["executable_path"] = chromium
    browser = p.chromium.launch(**options)
    context = browser.new_context(viewport={"width":1440,"height":900})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(BASE+"/") else route.abort())
    page = context.new_page()
    page.goto(BASE + "/v2/doctor")
    expect(page.get_by_role("heading", name="Guest sign-in")).to_be_visible()
    check_brand(page)
    logo = context.request.get(BASE + "/logo.png")
    assert logo.ok and logo.headers["content-type"] == "image/png"
    assert logo.body() == (Path(__file__).resolve().parents[1] / "static" / "logo.png").read_bytes()
    assert context.request.head(BASE + "/logo.png").ok

    expect(page.get_by_role("heading", name="Reviewer evidence")).to_have_count(0)
    assert context.request.get(BASE+"/api/v2/demo-videos").status==401
    page.get_by_label("Guest ID", exact=True).fill("guest")
    page.get_by_label("Password", exact=True).fill("incorrect")
    page.get_by_role("button", name="Sign in as guest").click()
    expect(page.get_by_role("alert")).to_have_text("Guest ID or password does not match.")
    page.get_by_label("Guest ID", exact=True).fill("guest")
    page.get_by_label("Password", exact=True).fill("chakra-demo")
    page.get_by_role("button", name="Sign in as guest").click()
    expect(page.get_by_role("heading", name="Try the guest workflow.")).to_be_visible()
    check_brand(page)
    evidence=page.get_by_role("region", name="Reviewer evidence")
    expect(evidence).to_be_visible()
    expect(evidence).to_contain_text("The browser walkthrough used typed input")
    expect(evidence).to_contain_text("a cold Docker Compose run, live microphone")
    expect(evidence).to_contain_text("offline Whisper")
    trace.append("signed-out gate, wrong password, genuine browser form login, and signed-in reviewer evidence")

    page.get_by_role("link", name="Open Backend Console").click()
    check_brand(page, toggle=True)
    expect(page.locator("#codeBox")).to_have_text(re.compile(r"^[0-9]{6}$"))
    code=page.locator("#codeBox").inner_text()
    assert context.request.get(BASE+f"/api/v2/rooms/{code}").status==200
    page.locator("#workerSel").select_option("cpu_preview")
    page.get_by_role("button",name="Apply Live Configuration").click()
    expect(page.locator("#cfgMsg")).to_contain_text("cpu_preview")
    trace.append("same session created and configured a local preview room")

    phone=context.new_page()
    phone.goto(BASE+f"/v2/phone?code={code}")
    check_brand(phone, toggle=True)
    expect(phone.locator("#status")).to_contain_text("Paired")
    doctor=context.new_page()
    doctor.goto(BASE+f"/v2/doctor?code={code}")
    check_brand(doctor, toggle=True)
    if not doctor.locator("#pId").inner_text().startswith("PROC-"):
        connect=doctor.get_by_role("button",name="Pair HUD")
        if connect.is_visible():
            connect.click()
    expect(doctor.locator("#pId")).to_have_text(re.compile(r"PROC-"))
    expect(doctor.get_by_role("button",name="Start Procedure")).to_be_disabled()
    doctor.locator("#demoAware").check()
    doctor.locator("#demoSharing").check()
    doctor.get_by_role("button",name="Record demo acknowledgement").click()
    expect(doctor.locator("#demoAckState")).to_contain_text("Acknowledgement recorded")
    doctor.get_by_role("button",name="Start Procedure").click()
    phone.get_by_role("button",name="Stream Clip").click()
    expect(doctor.locator("#hudStatus")).to_contain_text("PREVIEW ONLY",timeout=16000)
    trace.append("authenticated Phone and Doctor paired by actual WebSockets and streamed the included signal as preview")

    doctor.get_by_role("button",name="Patient history",exact=True).click()
    expect(doctor.get_by_role("heading",name="Patient evidence map")).to_be_visible()
    doctor.get_by_role("button",name="Close history",exact=True).click()
    note=doctor.get_by_role("textbox",name="Review or edit note text")
    note.fill("BBPS right 2 transverse 3 left 2; 8 millimeters observation in sigmoid.")
    doctor.get_by_role("button",name="Confirm & save note").click()
    expect(doctor.locator("#voiceLog")).to_contain_text("typed or pasted text")
    expect(doctor.locator("#tLoc")).to_have_text("Sigmoid colon")
    expect(doctor.locator("#bbpsTxt")).to_contain_text("7/9")
    note.fill("11 mm observation descending, actually 12 mm.")
    doctor.get_by_role("button",name="Confirm & save note").click()
    expect(doctor.locator("#voiceLog")).to_contain_text("Size and site were withheld")
    expect(doctor.locator("#noteReview")).to_contain_text("Needs review")
    doctor.reload()
    expect(doctor.locator("#noteReview")).to_contain_text("Needs review")
    doctor.get_by_role("button",name="Clarify this observation").click()
    note.fill("12 mm in descending colon")
    doctor.get_by_role("button",name="Save clarified observation").click()
    expect(doctor.locator("#voiceLog")).to_contain_text("Clarification saved")
    expect(doctor.locator("#noteReview")).to_be_hidden()
    note.fill("Correction to 16 mm.")
    doctor.get_by_role("button",name="Confirm & save note").click()
    expect(doctor.locator("#voiceLog")).to_contain_text("unlinked correction")
    expect(doctor.get_by_role("button",name="Clarify this observation")).to_have_count(0)
    doctor.once("dialog",lambda dialog: dialog.accept())
    doctor.get_by_role("button",name="End Procedure & Generate Report").click()
    expect(doctor.locator("#repBody")).to_contain_text("PRELIMINARY")
    expect(doctor.locator("#repBody")).to_contain_text("PENDING_HISTOPATHOLOGY")
    expect(doctor.locator("#repBody")).to_contain_text("Trainee observations")
    expect(doctor.locator("#repBody")).to_contain_text("8 millimeters observation in sigmoid.")
    expect(doctor.locator("#repBody")).to_contain_text("Sigmoid colon · 8 mm · Typed or pasted text")
    expect(doctor.locator("#repBody")).to_contain_text("Original wording before clarification")
    expect(doctor.locator("#repBody")).to_contain_text("Descending colon · 12 mm · Typed or pasted text")
    expect(doctor.locator("#repBody")).to_contain_text("Unlinked correction")
    expect(doctor.locator("#guestAudioNotice")).to_contain_text("Audio read-back and report sign-off are unavailable")
    expect(doctor.get_by_role("button",name="Speak Tamil discharge")).to_be_hidden()
    expect(doctor.locator("#signBtn")).to_be_disabled()
    cap = os.environ.get("CHAKRA_EVIDENCE_DIR")
    if cap:
        Path(cap).mkdir(parents=True, exist_ok=True)
        doctor.screenshot(path=str(Path(cap) / "CHAKRA-preliminary-report.png"), animations="disabled")
        doctor.get_by_role("heading",name="Trainee observations").scroll_into_view_if_needed()
        doctor.screenshot(path=str(Path(cap) / "CHAKRA-observations.png"), animations="disabled")
    resp=context.request.post(BASE+f"/api/v2/rooms/{code}/signoff",headers={"Origin":BASE},data={"hitl_attested":True})
    assert resp.status==403
    trace.append("fictional history, reviewed typed note and unsigned preliminary report; sign-off refused")

    page.goto(BASE)
    page.get_by_role("button",name="Sign out").click()
    expect(page.get_by_role("heading",name="Guest sign-in")).to_be_visible()
    expect(page.get_by_role("heading", name="Reviewer evidence")).to_have_count(0)
    assert context.request.get(BASE+f"/api/v2/rooms/{code}").status==401
    trace.append("logout revoked the same session")
    trace.append("exact PNG and favicon; equal light/dark sizing in Admin, Doctor, and Phone")
    context.close()
    browser.close()
print(json.dumps(trace,indent=2))
