#!/bin/sh
# Acceptance tests. Output is also saved to acceptance-output-<stamp>.txt.
# Needs: internet access to the public sources, and the local LLM running (or pass --no-llm as $1).
cd "$(dirname "$0")"
NOLLM="${1:-}"
OUT="acceptance-output-$(date +%Y%m%d-%H%M).txt"
{
echo "=== 0. cases ==="
./lc list
echo
echo "=== 1. CRIME: Watts family murders (convicted offender only) ==="
C=watts-family-murders
[ -f "cases/$C/case.json" ] || ./lc new-case --name "Christopher Watts" --alias "Chris Watts" --alias "Christopher Lee Watts" \
   --profile crime --case-name "Watts family murders" --role convicted --dob 1985-05-16 --location "Frederick, Colorado" --slug $C
# victims, relatives and witnesses: protected (no footprint, minors' and relatives' names redacted)
./lc add-person $C --name "Shanann Watts" --role victim
./lc add-person $C --name "Bella Watts" --role minor
./lc add-person $C --name "Celeste Watts" --role minor
./lc add-person $C --name "Sandi Rzucek" --role relative
./lc add-person $C --name "Frank Rzucek" --role relative
./lc add-person $C --name "Ronnie Watts" --role relative
./lc add-person $C --name "Cindy Watts" --role relative
./lc add-person $C --name "Nichol Kessinger" --role witness
./lc expand $C --depth 4 --budget 120 --maigret-top 200 $NOLLM || { echo "EXPAND FAILED (exit $?)"; }
./lc report $C
python3 - "$C" <<'PY'
import csv, sys
rows = list(csv.DictReader(open(f"cases/{sys.argv[1]}/leads.csv")))
v = [r for r in rows if r["status"] == "verified"]
ev = list(csv.DictReader(open(f"cases/{sys.argv[1]}/evidence.csv")))
strong = {e["lead_id"] for e in ev if e["tier"] in ("T1", "T2") and e["raw_sha256"]}
vs = [r for r in v if r["lead_id"] in strong]
print(f"leads={len(rows)} (need >=40)  verified={len(v)}  verified-with-T1/T2={len(vs)} (need >=15)")
print("PASS" if len(rows) >= 40 and len(vs) >= 15 else "FAIL")
PY
grep -c "^- " "cases/$C/report.md" | xargs echo "report bullet lines:"
grep -n "Channel-safe" "cases/$C/report.md"
ls -la "cases/$C/graph.html" "cases/$C/dossier.pdf"
echo
echo "=== 1b. RECORD LOOKUP: name in, record sheet and case file out ==="
./lc lookup --name "Christopher Watts" --alias "Chris Watts" --alias "Christopher Lee Watts" --dob 1985-05-16 \
   --location "Frederick, Colorado" --no-obsidian $NOLLM || echo "LOOKUP FAILED (exit $?)"
grep -n "Status:" cases/christopher-watts-record/record.md
ls -la cases/christopher-watts-record/dossier.pdf
./.venv/bin/python tools/check_watts.py christopher-watts-record
echo
echo "=== 2. SALES: RAW Coffee Company, Dubai ==="
S=raw-coffee-company
[ -f "cases/$S/case.json" ] || ./lc new-case --name "Kim Thompson" --profile sales-prospect --company "RAW Coffee Company" \
   --domain rawcoffeecompany.com --location "Al Quoz, Dubai, UAE" --slug $S
./lc expand $S --depth 3 --budget 40 $NOLLM || { echo "EXPAND FAILED (exit $?)"; }
./lc report $S
cat "cases/$S/prospect.md"
ls -la "cases/$S/dossier.pdf"
echo
echo "=== 3. GUARDRAIL TESTS ==="
./.venv/bin/python -m unittest discover -s tests -v
} 2>&1 | tee "$OUT"
echo "saved $OUT"
