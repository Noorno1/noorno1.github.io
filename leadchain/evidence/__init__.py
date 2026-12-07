"""lc evidence: catalog the primary evidence of a case that exists in lawful public sources.

Mugshots (official agency pages only), body-cam and dash-cam footage, 911 audio, interrogation and confession
recordings, statements as released or read into the record, court filings, affidavits, autopsy reports and press
releases. Download happens only on `lc evidence fetch`, only for public records whose licence allows it and whose
source allows it (robots.txt, terms); everything else is a link with a reason. See README.md, "lc evidence".

Modules: model (items, catalog files), guard (the hard rules), identity (two-anchor check for items), core
(discover / list / fetch / pack / request-draft / EVIDENCE.md) and one adapter per source.
"""
