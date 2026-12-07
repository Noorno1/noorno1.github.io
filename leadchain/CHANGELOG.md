# LeadChain changelog

## 2026-12-07: fixes from the Watts verification review

The review's live run gave 48 verified leads: 36 correct (75%), 11 wrong (including 1 wrong-person record)
and 1 unverifiable. The target was ≥95% correct and zero wrong-person records. These changes add no new
paid APIs, no new models and no new LLM; Qwen is still the only LLM. `llm.py` is unchanged.

### 1. Wrong-person match (BOP 77281-510)
- `identity.assess` matches a person only when **two strong anchors** agree. The anchors are: exact date
  of birth, exact age at the source's date, the case's city / county / court, case number, judge,
  custody facility, known sentence and employer. Weak evidence (birth year, approximate age, same state)
  never counts.
- Name plus one anchor, such as name plus approximate age, gives **possible namesake** (`namesake?`).
  It is never used as a fact.
- **Hard contradictions reject a source**: a different date of birth or middle initial, an impossible
  age, placement in another state, federal custody when the subject is in state custody, or a release
  when the sentence is life. Rejected sources get the new status `not-subject` and are **kept**,
  labelled "namesake – not the subject" in their own section with the reason. This happens in the
  report, the record sheet, the PDF and the graph.
- LeadChain learns case facts (case number, judge, court, facility, custody state, sentence) from
  matched pages, so later sources can be checked against them. `--court`, `--judge`, `--facility`,
  `--custody`, `--custody-state` and `--sentence` can supply them up front.
- Added the missed steps: a state DOC locator lookup in the custody state, a court-docket step, and
  search queries for the case name plus "sentenced", "People v." and the case number.

### 2. Wrong event labels
- Events are classified from the context of the sentence. A modal or future verb ("could face",
  "will be sentenced", "if convicted", "expected to") gives a **possible** event, never a fact.
  "Wanted" counts only in its law-enforcement sense ("wanted by police", "wanted for murder"),
  so "he wanted to…" is no longer an event (L0078 / L0095 / L0096 / L0105).
- A "tearful plea" in a TV appeal is not a court plea (L0102 / L0111). A conviction or sentence taken
  from a page published before the guilty plea is demoted to possible (L0100). "Could face a life
  sentence" is possible (L0109). A plea that mentions the expected sentence stays a plea (L0126).
  "Received 48 years … counts of tampering" is a sentence, not a charge.
- The timeline is resolved in date order, and the latest event decides the status.

### 3. Navigation text taken as fact (L0071)
- Navigation, aside, footer, related-links, "read more", sidebar and teaser blocks are dropped during
  HTML extraction. Headline lists after a "Read more" / "Related stories" header are dropped from text.

### 4. Blocked pages marked dead (L0057 / L0035 / L0040)
- HTTP 401/402/403/406/429/451 now means **"blocked/paywalled – retry"**. LeadChain retries once with a
  browser-like User-Agent, then tries archive.org, and keeps the lead open. Only 404 and 410 mean dead.
  robots.txt, rate limits and the request log apply to the retries too.

### 5. Redaction
- One pass covers **every output**: report, record sheet, graph, leads/evidence CSV, Obsidian note,
  the text drawn into the PDF, and the Qwen summary. It removes the names of minors, the victims'
  relatives and private witnesses. Names are found from context ("his daughters, …", "her father …",
  "witness …") and kept only as salted hashes in the case file.
- A **final scan fails the build** (exit code 3) if any protected name survives.
- Fixed the address false positive that turned "met in 2010 via Facebook" into "met in [address redacted]".

### 6. Qwen summary said "faces mandatory life imprisonment"
- Qwen is now given the resolved timeline (the latest event wins) and told not to use the future tense.
  A summary that uses future or conditional wording, or names a protected person, is rejected, and a
  plain-code summary built from the timeline is used in its place, with a note saying so.

### 7. Agreeing sources left open (plea L0017, DOB L0020, ~10 news pages)
- A claim is verified as **Tier 2** when two or more independent T1/T2 domains state it and at least one
  of them is identity-matched. A news page is verified when two or more of its claims are verified
  this way. Social accounts are excluded, so publisher accounts stay open.

### 8. `check_watts.py` passed with a wrong-person record
- It now checks the run against `tests/fixtures/watts_answer_key.json` and **fails** if any of these
  holds:
  - a wrong-person record is verified;
  - a known namesake is not labelled;
  - an event label or date is wrong, or a conviction comes from a page published before the plea;
  - navigation text is verified;
  - a key fact is missing (arrest, firing, plea, sentence terms, date of birth, judge, 2018CR2003,
    Dodge Correctional Institution in Wisconsin);
  - the court-docket or DOC step was skipped;
  - fewer than 95% of verified leads are correct;
  - the redaction scan finds a leak.
- `--structure-only` runs only the old structural checks.

### Tests
- 87 → 155 tests, all passing.
- New test files: `test_bug1_identity.py`, `test_bug2_3_events.py` (one test per review example),
  `test_bug4_7_fetch_agreement.py`, `test_bug5_6_redaction_summary.py` and `test_watts_answer_key.py`.
  The last runs the whole lookup against a simulated network (`tests/watts_sim.py`) and checks the
  answer key. It also plants a wrong person, a wrong label, a pre-plea conviction, navigation text, a
  missing fact and an unlabelled namesake, and expects each one to FAIL.
- Old assertions changed under the stricter two-anchor rule. Each loosened case is now matched again
  when a second anchor is added:
  - `test_identity.py`: "Christopher and Shanann Watts lived in Frederick", a case number alone and a
    date of birth alone are now `namesake?` (one anchor), no longer matched. A person placed in Ohio is
    now `mismatch` (rejected), no longer `namesake?`. The BOP test keeps all three records (one
    possible namesake, two rejected), where it used to drop two. The `watts()` fixture now passes
    `court="Weld County District Court"`.
  - `test_worldwide.py`: "John Example of Frederick" is `namesake?`; with the age added it is matched.
  - `test_watts_offline.py`: its small fixture has no answer-key facts, so it runs `check_watts` with
    structural checks only. The answer-key check moved to `test_watts_answer_key.py`.

### Rerun
- `tools/watts_offline_rerun.py` writes `WATTS-RERUN.md`. This is an **offline simulation**, not a live
  run: on the simulated network, 30 of 30 verified leads are correct, with zero wrong-person records,
  BOP 77281-510 rejected and labelled, and no redaction leaks. The live rerun commands are at the end of
  that file.
