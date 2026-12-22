"""Verify that every result file named in RESULTS.csv exists and matches its SHA-256 checksum.
After regenerating a result, rerun its command and then this script: seeded offline results should match,
while timing columns and live results differ between hosts."""
import csv, sys
from make_manifest import sha

bad = 0; n = 0
for row in csv.DictReader(open("RESULTS.csv")):
    n += 1
    try:
        ok = sha(row["file"]) == row["sha256"]
    except FileNotFoundError:
        ok = False
    if not ok:
        bad += 1; print("MISMATCH or MISSING:", row["file"], "(", row["item"], ")")
print(f"{n - bad} of {n} result files verified")
sys.exit(1 if bad else 0)
