"""Builds comparison graphs + summary table from Locust CSVs produced by run_matrix.sh."""
import csv
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

out = Path(sys.argv[1] if len(sys.argv) > 1 else "results/load_mock")
USERS, REPL = [1, 10, 25, 50, 100], [1, 2, 4]
rows = []
for r in REPL:
    for u in USERS:
        lp = out / f"r{r}_u{u}_stats.csv"   # written by Locust --csv
        if not lp.exists():
            continue
        for row in csv.DictReader(lp.open()):
            if row["Name"] == "Aggregated":
                n = int(row["Request Count"]); fails = int(row["Failure Count"])
                rows.append({"replicas": r, "users": u, "rps": float(row["Requests/s"]),
                             "avg_ms": float(row["Average Response Time"]),
                             "p95_ms": float(row["95%"] or 0), "err_pct": 100 * fails / max(n, 1)})
if not rows:
    sys.exit(f"no locust results in {out}")
with (out / "summary.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)

fig, ax = plt.subplots(1, 4, figsize=(20, 4.5))
for i, (k, lab) in enumerate([("rps", "Throughput (req/s)"), ("avg_ms", "Avg latency (ms)"),
                              ("p95_ms", "P95 latency (ms)"), ("err_pct", "Error rate (%)")]):
    for r in REPL:
        pts = [x for x in rows if x["replicas"] == r]
        ax[i].plot([x["users"] for x in pts], [x[k] for x in pts], marker="o", label=f"{r} replica(s)")
    ax[i].set_title(lab); ax[i].set_xlabel("Concurrent users"); ax[i].grid(alpha=.3); ax[i].legend()
fig.suptitle(f"Load test — {out.name}")
fig.tight_layout(); fig.savefig(out / "scaling.png", dpi=120)
print(open(out / "summary.csv").read())
