"""檢索評估：比較 jina-clip-v2 與 CLIP。

data/eval/queries.csv 欄位：query, relevant（相關料理編號，以「、」分隔）
指標：Precision@5、Recall@10、MRR，另外記錄平均回應時間。
"""
from __future__ import annotations

import csv
import time

from . import config, db
from .search import Engine


def metrics(ranked: list[str], relevant: set[str]) -> dict:
    p5 = sum(1 for x in ranked[:5] if x in relevant) / 5
    r10 = sum(1 for x in ranked[:10] if x in relevant) / (len(relevant) or 1)
    rr = next((1 / (i + 1) for i, x in enumerate(ranked) if x in relevant), 0.0)
    return {"P@5": p5, "R@10": r10, "MRR": rr}


def run(models: list[str]) -> None:
    path = config.DATA / "eval" / "queries.csv"
    with open(path, encoding="utf-8") as f:
        qs = [(r["query"], set(r["relevant"].split("、"))) for r in csv.DictReader(f)]
    lines = ["| 模型 | P@5 | R@10 | MRR | 平均秒數 |", "|---|---|---|---|---|"]
    with db.session() as con:
        for m in models:
            e = Engine(con, m)
            acc = {"P@5": 0.0, "R@10": 0.0, "MRR": 0.0}
            t0 = time.time()
            for q, rel in qs:
                ranked = [r.id for r in e.search(q, top_k=10).results]
                for k, v in metrics(ranked, rel).items():
                    acc[k] += v
            sec = (time.time() - t0) / len(qs)
            row = {k: v / len(qs) for k, v in acc.items()}
            lines.append(f"| {m}{'（無向量，規則式）' if e.vec is None else ''} | {row['P@5']:.3f} | {row['R@10']:.3f} | {row['MRR']:.3f} | {sec:.2f} |")
    report = "\n".join(lines)
    (config.DATA / "eval" / "report.md").write_text(report + "\n", encoding="utf-8")
    print(report)
