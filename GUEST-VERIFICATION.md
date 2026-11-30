# Guest reviewer verification

Verified on the isolated local synthetic host on 30 November 2026. This is not a production, live microphone, Wispr Flow, clinical, inference or Docker cold-start receipt.

- Four automated guest/API checks passed: signed-out and wrong-password handling, same-origin and loopback gating, cookie flags, separate rooms, positive and refused WebSockets, expiry and logout, draft reports, and server refusal of clinical sign-off.
- Chromium ran against the loopback Uvicorn endpoint with no browser API fixtures. It used the actual guest form, the actual Admin/Phone/Doctor pages, and real same-origin WebSockets. It paired the included fictional signal in CPU preview, opened history, saved a reviewed typed note (BBPS 7/9 and Sigmoid colon), generated a preliminary report with pending pathology and rejected the sign-off request. Logout revoked the room access.
- This package includes no production credentials, real patient data, model weights or real case material. The intentionally public demo credentials are guest / chakra-demo.
- Browser speech/device permissions, Wispr Flow, real detector, warehouse write, cloud services, production IAP and public reachability were not verified; no such claims are made.
- Docker CLI/daemon were unavailable in the recording environment; the Compose path binds to loopback in configuration but still requires a first cold build on the reviewer's Docker-capable computer. The previous handoff lacked the logo; this edition bundles the supplied logo as an image-only asset. Guest sessions and case routes stay gated.

## Jury Edition recheck

Fresh extraction of the preceding guest reviewer ZIP, with only the sign-in evidence copy, launch health probe, build-context exclusions, and corresponding test and README changes:

- Full native suite: 59 Python checks; 3 Node command checks. The exact Compose healthcheck command also passed against the native Uvicorn guest login and checked both the synthetic mode header and the expected form.
- Native Chromium guest run passed all five stages. It specifically found no reviewer-evidence heading before login or after logout, and confirmed that the signed-in region identifies typed input, the offline adapter demo, and the unverified cold Docker and live microphone checks.
- Compose was not run; Docker/Podman were absent. A passing healthcheck against Uvicorn does not attest to image build, container startup, physical microphones, production deployment, or online submission.

## New Logo recheck

The supplied transparent PNG is stored unchanged. Chromium verified it and the page favicon at signed-out guest entry, on guest home, and in the Console, Doctor and Phone views. The three operational views retain exactly the same logo dimensions in light and dark mode. The full guest workflow, all 59 native Python tests and all 3 Node intent tests passed. No clinical, Docker or public release verification was added.
