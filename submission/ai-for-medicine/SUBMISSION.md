# CHAKRA: spoken endoscopy finding → unsigned structured draft, with ambiguous measurements flagged before sign-off

AI for Medicine 2026 entry. Fictional cases only. Not a medical device, not clinically validated.

## The one claim

CHAKRA turns a dictated endoscopy finding into an unsigned structured draft (site, size in mm) and holds back any value it cannot commit unambiguously, so a self-correction such as "8 mm in the sigmoid, actually 16 mm" reaches the reviewer as a flag, not as a wrong number.

## Problem and who has it

During colonoscopy the endoscopist's hands are sterile, so findings are dictated or written up afterwards. Site and size drive the surveillance interval (≥10 mm is a high-risk criterion in USMSTF 2020), so a size that is transcribed wrongly and signed without anyone noticing changes patient follow-up. The person who has the problem is the endoscopist signing the report; the person harmed by a silent error is the patient.

## Method

Pipeline at the evaluated revision (all code in this repository, nothing generated at runtime):

1. **Speech → text.** Browser Web Speech API in the Doctor view, or a typed note. The text always lands in an editable draft field first; nothing is saved until the clinician presses *Confirm & save note*.
2. **Identifier masking.** `scrub_phi()` masks 12-digit and 10-digit identifier patterns (`clinical_pipeline.py`). This is pattern masking, not de-identification.
3. **Deterministic extraction.** `_parse_local_voice()` (`clinical_pipeline.py`) splits the note into clauses, removes the BBPS prep span, and extracts site and size from the single finding clause only when they are unambiguous.
4. **Abstain/flag rules.** The parser sets `observation_needs_review` and commits **no** value when it sees: more than one size, a size plus a non-mm unit, or a correction cue (`actually`, `sorry`, `I mean`, `make that`, `scratch that`, `correction`, `not <n>`, ...). Negated, prep-score and hedged clauses (`about`, `or`, `between`) are not committed.
5. **Optional LLM corroboration.** If a Gemini endpoint is configured, its JSON output is accepted only if it equals the deterministic result field-for-field. It can never add or change a value. In the evaluated reviewer build it is disabled.
6. **Draft and gate.** `/end-report` produces a `PRELIMINARY` report with `PENDING_HISTOPATHOLOGY`; flagged observations carry `needs_review: true` and a null size. Sign-off is refused by the server in the reviewer build. A flagged observation can be clarified only by an explicit typed note tied to that observation's ID.

## Evaluation

**What is measured.** Per script: site exact match, size exact match (mm), whether the observation was flagged, **silent wrong value** (a non-null value that differs from the intended value, with no flag), and **silent omission** (a stated value that disappears with no flag). A flag and a correct value are separate outcomes: a flagged correction is *not* counted as correct.

**Data.** 60 fictional dictation scripts in 9 categories (`eval/scripts_v1.json`, sha256 `5b55985a…0c0ae6`). Each has the intended final site/size and whether a careful reviewer would want it surfaced. **0 speakers: the scripts are text, entered through the same `/voice-note` endpoint the microphone path uses. Speech recognition is not evaluated.**

**System under test.** Revision `de3cc075f28629995ea847d3f737b3b88e68e8a6` built with its own `docker-compose.yml`, driven over real HTTP: new room → consent → start → `/voice-note` → `/end-report`. Output read from the unsigned report's `confirmed_observations`.

**Baselines on the same 60 scripts.** *Plain transcript* (text kept, no fields extracted). *Rule-first* (first site word + first `N mm`). *Rule-last* (last site + last `N mm`, a naive way to honour corrections). No baseline ever flags.

| Arm | Site + size both exact | Site exact | Size exact | **Silent wrong value (any field)** | Silent size omission | Flagged |
|---|---:|---:|---:|---:|---:|---:|
| **CHAKRA (de3cc075)** | **39/60** | 47/60 | 41/60 | **1/60** | 8/60 | 13/60 |
| Rule-last | 38/60 | 48/60 | 46/60 | 15/60 | 5/60 | 0 |
| Rule-first | 28/60 | 46/60 | 38/60 | 25/60 | 5/60 | 0 |
| Plain transcript | 9/60 | 11/60 | 13/60 | 0/60 | 47/60 | 0 |

- **Flag behaviour:** 13/23 scripts that should be surfaced were flagged; 0/37 clean scripts were flagged.
- **Corrections (n=10):** CHAKRA flags 10/10 and resolves 0/10. It never guesses, so the reviewer has to re-enter the value. **On this script set the naive rule-last baseline resolves all 10 corrections correctly.** CHAKRA's advantage is not on corrections. It comes from the cases where "take the last number" is confidently wrong: negations ("No polyps in the sigmoid" → rule-last records a sigmoid finding; 4 scripts), two findings in one note (4), a measurement of equipment rather than a polyp (1), and hedged sizes (5). For hedges I defined the gold as "no single committable value". Under a laxer definition rule-last's silent errors drop from 15 to 10, which is still 10× CHAKRA's.
- **Median time from saving the note to the unsigned draft:** 4.0 ms (p90 5.9 ms), loopback HTTP on a cloud Linux container, excluding speech recognition and human review. This is server time only; it says nothing about clinician time saved.
- **By category (CHAKRA, both-exact / flagged / silent wrong):** clean 12/12/0/0 · ASR-style 9/10/0/0 · correction 0/10/10/0 · negation 5/5/0/0 · BBPS+finding 6/6/0/0 · cm units 0/4/0/0 · hedge/range 4/5/0/0 · two findings 3/4/3/0 · ASR errors 0/4/0/1.

**Where it fails (read this before the table above):**
- **cm sizes vanish silently (4/4).** "1.2 cm polyp in the rectum" yields site = Rectum, size = null, **no flag**. The draft looks complete except for a missing size. That is the largest safety gap found.
- **Hedged sizes are dropped without a flag (4/4 of the hedges that named one site).** Not wrong, but not surfaced either.
- **Speech-recognition mishearings are invisible.** "sixty" heard as "16 mm" (I04) is committed as 16 mm with no flag: the only silent wrong value in the set, and no text-level rule can catch it. Misspelt sites ("sigmoyd", "seek um") are dropped without a flag.
- **Terse shorthand is missed:** "Polyp, sigmoid, 7 mm." → nothing extracted, no flag.

**Reproduce (≈5 min):**
```bash
docker compose up --build -d          # from the repository root at this revision
python3 submission/ai-for-medicine/eval/run_eval.py submission/ai-for-medicine/eval/scripts_v1.json --out /tmp/results.json
docker compose down
```
The harness is standard-library Python. It starts a new guest session every five scripts (the reviewer caps a session at six rooms) and waits out the reviewer's 30-requests-per-minute limit, so it takes a few minutes. The extraction is deterministic: there are no seeds, and reruns produced the same numbers.

**Threats to validity, stated plainly:**
- The scripts were written by an AI assistant **after reading the parser source**, so they are not blind and probably flatter the system. An independent, blinded script set is the most important missing piece.
- 60 scripts, 0 human speakers, 0 real cases. These are not clinical accuracy figures.
- The baselines are simple. They show what the abstain rules buy, not that CHAKRA beats a competent system.

## Who benefits, and who could be harmed

**Benefits:** endoscopists who dictate, because corrections and ambiguous sizes come back as explicit review items rather than plausible-looking numbers; reviewers and auditors, because the source wording is kept beside every extracted field.

**Harms and how they could happen:**
- **A missing size read as "no size stated".** cm sizes and hedged sizes are dropped with no flag (see above). A reviewer skimming the draft could sign a report without the size, and that size changes surveillance at the 10 mm threshold.
- **Speech-recognition errors pass through.** Number homophones (sixteen/sixty, fifteen/fifty) produce confident wrong values. Mitigation at present: the transcript is shown for review before saving. That depends on the clinician reading it.
- **Automation bias.** A clean-looking draft invites rubber-stamping. The reviewer build refuses sign-off entirely; a deployed version would need per-field confirmation.
- **Privacy.** In Chrome, Web Speech API audio is processed by Google's speech service, so dictated audio leaves the device. The identifier masking is two regular expressions and is not de-identification. Use fictional content only.
- **Scope creep.** The wider repository contains a polyp-detection overlay. It is **not** part of this entry, has no benchmark here, and must not be read as diagnostic.

## Limitations

- Text-level evaluation only; ASR accuracy, microphones, accents, noise and code-switching (e.g. Tamil–English) are untested.
- English, one finding per note. Multi-finding notes are flagged, not split.
- No morphology, count, Paris classification or histology fields.
- Native test suite at this revision: 64/65 pass; one stale test expects the old, less conservative behaviour on "6 cm and 7 mm in sigmoid" (the parser now flags it instead).
- The reviewer build is loopback-only and synthetic. Cloud deployment, identity, warehouse writes and the detector are outside this entry.

## With another month

1. Blinded script set written by two people who have not seen the code, plus 5+ speakers reading it aloud, and report WER next to field accuracy.
2. Convert cm to mm, and flag any dropped size instead of returning null.
3. Number-homophone guard: flag sizes ≥13 mm that came from speech for read-back confirmation.
4. Per-field confirm before sign-off, and measure the reviewer's time per draft with real users.

## Attribution

- Python libraries in the reviewer image: FastAPI, Uvicorn, HTTPX, python-multipart, Pillow (versions pinned by range in `Dockerfile.judge`). Playwright for the browser check.
- Browser speech recognition: the Web Speech API as implemented by the user's browser (Google's service in Chrome).
- Clinical thresholds: USMSTF 2020 / ESGE 2020 surveillance criteria and the Boston Bowel Preparation Scale, as cited in the code.
- No dataset, model weights or patient data are included or used in this entry. The full application's code names public colonoscopy video clips (LDPolypVideo, SUN-SEG) stored outside the repository; they are not used by the reviewer or the evaluation.

## AI tools used

Claude (Anthropic) generated most of the application code from my written task prompts (kept in the repository history) and wrote the evaluation harness, the 60 fictional test scripts, the baselines and the first draft of the write-up; Gemini models on Vertex AI were used as automated reviewers in an adversarial code and security review; I reviewed the code under evaluation and can explain _parse_local_voice() and its flag rules.
