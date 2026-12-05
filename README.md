## AI for Medicine 2026 entry

**Claim:** CHAKRA turns a dictated endoscopy finding into an unsigned structured draft, and flags ambiguous measurements instead of guessing them. Fictional cases only. Not clinically validated.

- Write-up (problem, method, evaluation, who could be harmed, limitations, attribution): [`submission/ai-for-medicine/SUBMISSION.md`](submission/ai-for-medicine/SUBMISSION.md)
- Demo video: https://youtu.be/fsmD2cVZCvg (2:58, fictional case). It is a watermarked re-upload of a demo recorded on 30 Nov 2026 on this reviewer build for an earlier hackathon round. The voiceover is generated speech and the app input is a captured test session, not a live microphone. From about 2:00 the preliminary report shows a clarified size correction and an unlinked correction marked Needs review; the evaluation is in the write-up.
- Result on 60 fictional text scripts: 39/60 site+size exact; **1/60 silent wrong value** compared with 15/60 for a last-number rule baseline; 10/10 self-corrections flagged. Speech recognition is not evaluated. Read the failure list in the write-up before the headline numbers.
- Run the app: `docker compose up --build`, then open http://127.0.0.1:8080 (details below).
- Reproduce the evaluation (~5 min, app running): `python3 submission/ai-for-medicine/eval/run_eval.py submission/ai-for-medicine/eval/scripts_v1.json --out /tmp/results.json`
- Prior publication: an earlier version of this project was submitted to the Google Cloud & Vertex AI Buildathon and to Scaler × Wispr Flow Round 2. Code under evaluation: `de3cc075`, unchanged here. This branch adds only the evaluation and the write-up.
- AI tools used: Claude (Anthropic) generated most of the application code from my written task prompts (kept in the repository history) and wrote the evaluation harness, the 60 fictional test scripts, the baselines and the first draft of the write-up; Gemini models on Vertex AI were used as automated reviewers in an adversarial code and security review; I reviewed the code under evaluation and can explain _parse_local_voice() and its flag rules.

---

# CHAKRA V2 · Synthetic Guest Reviewer

Start the **local-only** reviewer from the root of this release revision:

    docker compose up --build

On the same computer, open **http://127.0.0.1:8080**. Docker is configured to publish only to loopback. Use the same address and port throughout. Open a fresh private browser window to establish signed-out access. The first Docker build needs internet access to fetch Python packages; the running fixture has no cloud credentials or model weights.

| Public demonstration credential | Value |
|---|---|
| Guest ID | `guest` |
| Password | `chakra-demo` |

These intentionally public credentials work only on the packaged synthetic reviewer; they are not production credentials. The guest session expires after 30 minutes and keeps rooms private from other local guest sessions. Sign out on the reviewer home to end it. Do not deploy, tunnel or expose the synthetic fixture to another device or network. Never add real patient files, model weights, cloud credentials or a production origin.

### Try the workflow

1. Sign in, then open **Backend Console**. Open Setup, note the displayed pairing code, select **CPU preview (no detector)** and apply the room configuration.
2. From the console, open **Phone Streamer** and **Doctor HUD** in the same signed-in browser. If entering the code manually, use the same code in both.
3. Record the fictional acknowledgment in Doctor and start the Doctor procedure. On Phone choose the included test signal and **Stream Clip**. This is a preview of synthetic frame transport. It is not inference.
4. Open **Patient history** to inspect the fictional evidence map. In the Doctor note field, type `BBPS right 2 transverse 3 left 2; 8 millimeters observation in sigmoid.` and choose **Confirm & save note**.
5. Choose **End Procedure & Generate Report**. Verify a preliminary, unsigned report with pending pathology. The guest reviewer blocks clinical sign-off and warehouse writes.
6. You can also use the **Command guide** and explicitly reviewed text commands. Browser speech recognition requires browser/provider support and a deliberately enabled microphone. External Wispr Flow text may populate an editable field, but this package does not launch or verify it.

### Check launch and shut down

In another terminal, run `docker compose ps`. The health check verifies that the packaged synthetic guest login page loads. It does not test voice, WebSockets, the clinical app, or cloud endpoints. If the service does not become healthy, read `docker compose logs judge` and check that host port 8080 is available. Do not expose the reviewer to the network to work around a local conflict.

After signing in, confirm that you see **Try the guest workflow.** Then follow steps 1–5. Sign out in the browser and run `docker compose down` to stop the local container. A cold-Compose receipt should record the exact source SHA, command, container health, and result of the guest workflow separately from any native verification.

### Developer verification

With FastAPI, Uvicorn, HTTPX, Pillow, python-multipart and pytest in a local environment, the isolated reviewer access and report smoke can be run as follows:

    PYTHONPATH=.:tests CHAKRA_VOICE_DEMO_ENABLED=1 ENV=development python -m pytest -q tests/test_guest_reviewer.py

If testing natively rather than through Compose, stay on loopback:

    PYTHONPATH=.:tests CHAKRA_VOICE_DEMO_ENABLED=1 ENV=development python -m uvicorn guest_review:app --no-proxy-headers --host 127.0.0.1 --port 8080

The root [environment example](.env.example) documents the local defaults and optional settings. Do not copy it to `.env` for the reviewer. No API keys, Google Cloud account, model weights, or externally supplied environment variables are required. Compose sets `ENV=development`, `CHAKRA_VOICE_DEMO_ENABLED=1`, `PYTHONPATH`, and `PYTHONDONTWRITEBYTECODE` inside the container. Optional cloud settings in the underlying app (`GOOGLE_CLOUD_PROJECT`, `GCS_BUCKET`, `IAP_AUDIENCE`, `IAP_ACCESS_BUCKET`, `VERTEX_LOCATION`, `GEMINI_MODEL`, `TTS_MODEL`, and `VISION_URL`) are not used by the reviewer. Do not set cloud credentials. Do not use the underlying test adapter as a service entry point.

---

### Submission
- [Final pitch PDF](https://drive.google.com/file/d/1dMpnXeKo1ZdtTTkl_cgH_X1zS1Us28oZ/view) and [submission checklist](https://drive.google.com/file/d/1WOP25R0WR-vWSBhDr5gaFo_vBDOoCtFy/view). The older PDF under `docs/` is historical and is not the submission deck.
- [Demo video](https://youtu.be/CsNzMcH3WzA). The current video demonstrates reviewed typed input, not physical-microphone use or Wispr Flow during development.
- This reviewer is an isolated skills-lab prototype. It does not contain patient recordings, private evaluation results, or clinical detector weights.
