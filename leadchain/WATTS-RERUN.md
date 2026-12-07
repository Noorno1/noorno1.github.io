# Watts rerun: OFFLINE SIMULATION

Generated 2026-12-07 by `tools/watts_offline_rerun.py`.

> **This is not a live run.** The build container can't reach the research sites. The full LeadChain
> pipeline ran against `tests/watts_sim.py`, a simulated network of test pages that reproduces the
> failures in the review: the BOP namesake 77281-510, a CourtListener Ohio namesake, 402/403/406/429
> responses, 404/410 pages, a "Read more" related-stories list, "wanted to", a pre-plea "convicted",
> "could face", the victims' relatives' names, and (retest 3) news pages in hostile markup. The local
> LLM was off, so the summary is the plain-code timeline.
> Repeat the run live on the Mac with the commands at the end.

## Before and after

The simulated news pages use the markup that defeated the previous extractor (a site wrapper whose
class contains "nav", paywall/subscribe and share wrappers, an unclosed share bar, unclosed tags), and
trafilatura is switched off, so the built-in extractor alone has to carry the run.

| | Live review (round 2) | Live retest 3 (previous code) | Previous code, simulated | This code, simulated |
|---|---|---|---|---|
| Verified leads | 48 | 0 | 0 | 53 |
| Verified leads matching the answer key | 36 (75%) | 0 | 0 | 53 (100%) |
| Wrong (including wrong person) | 11 | 0 | 0 | 0 |
| Wrong-person records verified | 1 (BOP 77281-510) | 0 | 0 | 0 |
| Saved HTML pages that gave text (≥ 400 chars) | – | NZ Herald 0, CBS 0, Denver7 22 chars | 1 of 12 | 13 of 13 |
| Total leads | 129 | – | 41 | 84 |
| check_watts | passed wrongly | – | FAIL (key facts missing) | PASS |

"Previous code, simulated" was measured with `tools/compare_versions.py` against commit 3bb5f4f. The
simulated network is smaller than the live web, so totals are not comparable with the live runs; the
share of verified leads that are correct, and whether the run verifies at all, are what matter.

Leads by status: dead 1, namesake? 4, not-subject 6, open 20, verified 53.

## Answer-key checks

| Check | Result | Detail |
|---|---|---|
| verified leads that are neither identity-matched nor verified by agreement | PASS | 0: |
| Weld County case material verified | PASS | 15 lead(s) |
| 2018 news (T2) verified | PASS | 34 lead(s) |
| Wikipedia article verified | PASS | https://en.wikipedia.org/wiki/Chris_Watts, https://en.wikipedia.org/wiki/Chris_Watts, https://en.wikipedia.org/wiki/Chris_Watts, https://en… |
| report lists 'Possible namesakes (not this person)' | PASS |  |
| report lists 'Namesakes – not the subject (rejected)' | PASS |  |
| record sheet lists 'Possible namesakes (not this person)' | PASS |  |
| record sheet lists 'Namesakes – not the subject (rejected)' | PASS |  |
| report verified count = leads.csv | PASS | report 53 vs 53 |
| no wrong-person record among verified leads | PASS | none |
| known namesakes kept and labelled 'namesake – not the subject' | PASS | ok |
| no wrong event labels | PASS | none |
| no verified lead marked certainty=possible (only stated facts are verified) | PASS | none |
| no navigation / related-stories text verified | PASS |  |
| every key fact verified | PASS | all found |
| court-docket and state DOC steps done (custody state searched) | PASS | ok |
| at least 95% of verified leads correct | PASS | 53/53 = 100.0% |
| redaction scan: no protected name in any output | PASS | 6 outputs, 11 names on the redact list |

## Key facts and the leads that verify them

| Fact | Leads |
|---|---|
| Arrested 15 Aug 2018 | L0039, L0044, L0057, L0065, L0072, L0073 |
| Fired by Anadarko the same day | L0044 |
| Guilty plea 6 Nov 2018 | L0017, L0038, L0042, L0043, L0048, L0056, L0064, L0071 |
| Sentenced 19 Nov 2018 | L0018, L0023, L0024, L0040, L0043, L0044, L0045, L0050 |
| Five life terms without parole | L0018, L0040, L0045, L0050, L0055, L0063, L0070 |
| Plus 48 years (unlawful termination of pregnancy) | L0018 |
| Plus 12 years x3 (tampering with a body) | L0018 |
| Date of birth 16 May 1985 | L0019, L0046, L0058, L0066, L0074 |
| Judge Marcelo Kopcow | L0017, L0041, L0055, L0063, L0070 |
| Case number 2018CR2003 | L0017, L0022, L0038, L0039 |
| Custody: Dodge Correctional Institution, Waupun, WI | L0037, L0054, L0060, L0068, L0076 |

## Namesakes: not the subject (rejected, kept, labelled)

| Lead | Source | Reason |
|---|---|---|
| L0003 | Rejected record from courtlistener.com: namesake – not the subject (d… | placed in a different state (Ohio) |
| L0004 | Rejected record from courtlistener.com: namesake – not the subject (d… | placed in a different state (Ohio) |
| L0079 | Rejected record from thepeterboroughexaminer.com: namesake – not the … | reported at large, but the subject is serving life in prison |
| L0080 | Rejected record from stcatharinesstandard.ca: namesake – not the subj… | reported at large, but the subject is serving life in prison |
| L0081 | Rejected record from ottawasun.com: namesake – not the subject (detai… | local paper in Ottawa, Canada, nothing links the page to the subject |
| L0082 | Rejected record from bop.gov: namesake – not the subject (details wit… | federal custody (Bureau of Prisons), but the subject is held in state prison |

## Possible namesakes (one anchor or none; not used as facts)

| Lead | Source | Why it is not matched |
|---|---|---|
| L0029 | Cited in Wikipedia 'Watts family murders - Wikipedia': https://kdvr.c… | full name, name only, from the search title only, not fetched |
| L0031 | Cited in Wikipedia 'Watts family murders - Wikipedia': https://heavy.… | full name, name only, from the search title only, not fetched |
| L0032 | Cited in Wikipedia 'Watts family murders - Wikipedia': https://people… | full name, name only, from the search title only, not fetched |
| L0078 | Christopher Watts arrested | full name, name only, from the search title only, not fetched |

## Redaction scan

- Outputs scanned: report.md, record.md, graph.html, leads.csv, evidence.csv, dossier.pdf (text drawn into the PDF).
- Name variants on the hashed redact list (minors, the victims' relatives, the witness): 11.
- Leaks: **none**.
- Any leak makes the build exit with code 3 (`leadchain.py` `_final_scan`).

## Fetching

- Blocked or paywalled, kept open with the note "blocked/paywalled – retry": kdvr.com, people.com.
- Recovered from archive.org: 1 lead(s).
- Dead (404/410 only): nationalpost.com.
- Verified because 2+ independent reputable sources agree (Tier 2): 0 lead(s).
- Sources unavailable during the run: html.duckduckgo.com, web.archive.org (CDX search), people.com.

## Verified leads

A verified lead means the source is about the subject (identity matched, or 2+ sources agree).
An event marked *possible* ("could face", "if convicted", or published before the plea) is
kept as context and is never counted as a fact.

| Lead | Tier | Event | Summary |
|---|---|---|---|
| L0016 | T3 | wikipedia | Watts family murders - Wikipedia |
| L0017 | T3 | plea | On November 6, 2018, Watts pleaded guilty to nine counts in Weld County District Court, case number 18CR2003,… |
| L0018 | T3 | sentence | On November 19, 2018, Watts was sentenced to five life sentences without the possibility of parole, three con… |
| L0019 | T3 | fact: dob | Christopher Lee Watts (born May 16, 1985) murdered his pregnant wife, [victim], and their daughters, [child],… |
| L0022 | T1 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.weldgov.com/files/sharedassets/public/da/2… |
| L0023 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.cnn.com/2018/11/19/us/chris-watts-sentenci… |
| L0024 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.nytimes.com/2018/11/19/us/chris-watts-sent… |
| L0025 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://apnews.com/article/7d3b1d1c2e5f4a3b9c0e1f2a3b4… |
| L0026 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.greeleytribune.com/2018/11/06/chris-watts-… |
| L0027 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.coloradoan.com/story/news/2018/11/19/chris… |
| L0028 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.cbsnews.com/news/chris-watts-tv-interview-… |
| L0033 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.denverpost.com/2018/12/05/chris-watts-move… |
| L0034 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.nzherald.co.nz/world/chris-watts-the-insid… |
| L0035 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.thedenverchannel.com/news/local-news/chris… |
| L0036 | T2 | ref | Cited in Wikipedia 'Watts family murders - Wikipedia': https://www.news24.com/news24/world/news/watch-chris-w… |
| L0037 | T3 | fact: custody_state | On December 5, 2018, he was moved to Dodge Correctional Institution in Waupun, Wisconsin. [victim]'s father, … |
| L0038 | T1 | plea | Christopher Watts pleaded guilty on November 6, 2018 to nine counts, including three counts of first-degree m… |
| L0039 | T1 | arrest | Christopher Watts was arrested on August 15, 2018 by the Frederick Police Department. |
| L0040 | T2 | sentence | Chris Watts, 33, of Frederick, Colorado, was sentenced on November 19, 2018 to five life sentences without th… |
| L0041 | T2 | wikipedia-ref | Weld County District Judge Marcelo Kopcow imposed the sentence on Watts on November 19, 2018. |
| L0042 | T2 | plea | Watts pleaded guilty on November 6, 2018 to avoid the death penalty. |
| L0043 | T2 | sentence | Christopher Watts, 33, who pleaded guilty on November 6, 2018 to killing his family, was sentenced on Novembe… |
| L0044 | T2 | arrest | Anadarko Petroleum fired Watts on August 15, 2018, the day he was arrested. |
| L0045 | T2 | sentence | (AP) — Chris Watts, 33, was sentenced on Nov. 19, 2018 in Weld County to five life sentences without parole. |
| L0046 | T2 | wikipedia-ref | Christopher Watts was born May 16, 1985, in Spring Lake, North Carolina, and later moved to Frederick. |
| L0047 | T2 | wikipedia-ref | The victims, Watts and her two daughters, were found on an oil site; her husband, Watts, led police there. |
| L0048 | T2 | plea | Chris Watts, 33, of Frederick pleaded guilty on November 6, 2018 and is expected to be sentenced to life with… |
| L0050 | T2 | sentence | Chris Watts, 33, of Frederick, was sentenced on November 19, 2018 in Weld County District Court to five life … |
| L0051 | T2 | wikipedia-ref | Chris Watts, 33, of Frederick, Colorado, made a tearful plea for the safe return of his family in a TV interv… |
| L0054 | T2 | wikipedia-ref | Chris Watts, 33, of Frederick, was moved on December 5, 2018 to Dodge Correctional Institution in Waupun, Wis… |
| L0055 | T2 | sentence | On November 19, 2018, Weld County District Judge Marcelo Kopcow sentenced Watts to five life sentences withou… |
| L0056 | T2 | plea | On November 6, 2018, Watts pleaded guilty to all nine counts in Weld County District Court under an agreement… |
| L0057 | T2 | arrest | Christopher Watts, 33, of Frederick, Colorado, was arrested on August 15, 2018, two days after his pregnant w… |
| L0058 | T2 | wikipedia-ref | Court records show that Christopher Lee Watts was born on May 16, 1985, and grew up in Spring Lake, North Car… |
| L0059 | T2 | fact: agencies | Investigators from the Frederick Police Department, the Colorado Bureau of Investigation and the FBI searched… |
| L0060 | T2 | wikipedia-ref | In December 2018, Watts was moved out of Colorado for his safety and is now held at Dodge Correctional Instit… |
| L0061 | T2 | charge | Watts was charged with nine counts, including three counts of first-degree murder, one count of unlawful term… |
| L0062 | T2 | fact: prosecutors | District Attorney Michael Rourke said the agreement was reached with the support of the victims' family, who … |
| L0063 | T2 | sentence | On November 19, 2018, Weld County District Judge Marcelo Kopcow sentenced Watts to five life sentences withou… |
| L0064 | T2 | plea | On November 6, 2018, Watts pleaded guilty to all nine counts in Weld County District Court under an agreement… |
| L0065 | T2 | arrest | Christopher Watts, 33, of Frederick, Colorado, was arrested on August 15, 2018, two days after his pregnant w… |
| L0066 | T2 | wikipedia-ref | Court records show that Christopher Lee Watts was born on May 16, 1985, and grew up in Spring Lake, North Car… |
| L0067 | T2 | wikipedia-ref | Investigators from the Frederick Police Department, the Colorado Bureau of Investigation and the FBI searched… |
| L0068 | T2 | wikipedia-ref | In December 2018, Watts was moved out of Colorado for his safety and is now held at Dodge Correctional Instit… |
| L0069 | T2 | charge | Watts was charged with nine counts, including three counts of first-degree murder, one count of unlawful term… |
| L0070 | T2 | sentence | On November 19, 2018, Weld County District Judge Marcelo Kopcow sentenced Watts to five life sentences withou… |
| L0071 | T2 | plea | On November 6, 2018, Watts pleaded guilty to all nine counts in Weld County District Court under an agreement… |
| L0072 | T2 | arrest | Chris Watts made an emotional plea on television in Frederick, Colorado, asking for the safe return of his pr… |
| L0073 | T2 | arrest | Christopher Watts, 33, of Frederick, Colorado, was arrested on August 15, 2018, two days after his pregnant w… |
| L0074 | T2 | wikipedia-ref | Court records show that Christopher Lee Watts was born on May 16, 1985, and grew up in Spring Lake, North Car… |
| L0075 | T2 | wikipedia-ref | Investigators from the Frederick Police Department, the Colorado Bureau of Investigation and the FBI searched… |
| L0076 | T2 | wikipedia-ref | In December 2018, Watts was moved out of Colorado for his safety and is now held at Dodge Correctional Instit… |
| L0077 | T2 | charge | Watts was charged with nine counts, including three counts of first-degree murder, one count of unlawful term… |

## Live rerun on the Mac

```
cd ~/leadchain
./lc lookup --name "Christopher Watts" --alias "Chris Watts" --alias "Christopher Lee Watts" \
    --dob 1985-05-16 --location "Frederick, Colorado" \
    --court "Weld County District Court" --custody state --custody-state WI
.venv/bin/python tools/check_watts.py      # exit 0 = PASS against the answer key
```

`--court` and `--custody` are optional; LeadChain learns both from matched pages.
Pass them to make the BOP check reject federal records from the start.
