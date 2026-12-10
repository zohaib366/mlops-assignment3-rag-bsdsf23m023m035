"""Collects results/eval/*.json into a comparison table (markdown + csv) and a bar chart."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

d = Path("results/eval")
rows = [json.load(open(f)) for f in sorted(d.glob("*.json")) if not f.name.startswith("summary")]
cols = ["label", "faithfulness", "answer_relevancy", "llm_context_precision_with_reference",
        "context_recall", "answer_correctness", "abstention_accuracy_unanswerable",
        "abstention_accuracy_irrelevant", "false_abstention_rate", "avg_latency_s", "p95_latency_s"]
df = pd.DataFrame(rows).reindex(columns=cols).round(3)
df.to_csv(d / "summary_experiments.csv", index=False)
(d / "summary_experiments.md").write_text(df.to_markdown(index=False))
print(df.to_markdown(index=False))
m = df.set_index("label")[cols[1:6]].dropna(how="all")
if not m.empty:
    ax = m.plot.bar(figsize=(12, 5), rot=20); ax.set_ylim(0, 1); ax.set_title("RAG quality by configuration")
    plt.tight_layout(); plt.savefig(d / "experiments.png", dpi=120)
