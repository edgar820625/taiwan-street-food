"""檢索評估：文字查詢與照片查詢，比較 jina-clip-v2、CLIP 與純規則式（網站在瀏覽器裡的做法）。

文字查詢：data/eval/queries.csv
  欄位：query, type（查詢類型）, relevant（完全相關，2 分）, partial（部分相關，1 分），料理編號以「、」分隔。
  指標：P@5、R@10（只算完全相關）、MRR（第一個完全相關的名次）、nDCG@10（依 2／1／0 分級）。
照片查詢（Image-to-Recipe）：留一法，每道台灣小吃最多取 3 張照片當查詢，比對時扣掉那張照片本身。
  正確答案 = 照片所屬的料理（2 分）；同分類且有共同主要食材的料理算部分相關（1 分）。
  指標：Top-1、Top-5 準確率、MRR、nDCG@10；另外看「外觀相似清單」前 6 道的同分類比例與主要食材相近度。
結果寫到 data/eval/report.md。
"""
from __future__ import annotations

import csv
import json
import math
import time
from collections import defaultdict

import numpy as np

from . import config, db
from .search import Engine


def _ids(s: str) -> list[str]:
    return [x for x in (s or "").split("、") if x]


def load_queries() -> list[dict]:
    with open(config.DATA / "eval" / "queries.csv", encoding="utf-8") as f:
        out = []
        for r in csv.DictReader(f):
            rel = set(_ids(r["relevant"]))
            grade = {i: 1 for i in _ids(r.get("partial", ""))}
            grade.update({i: 2 for i in rel})
            out.append({"q": r["query"], "type": r.get("type") or "其他", "rel": rel, "grade": grade})
    return out


def ndcg(ranked: list[str], grade: dict[str, int], k: int = 10) -> float:
    dcg = sum((2 ** grade.get(x, 0) - 1) / math.log2(i + 2) for i, x in enumerate(ranked[:k]))
    ideal = sorted(grade.values(), reverse=True)[:k]
    idcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


def metrics(ranked: list[str], relevant: set[str], grade: dict[str, int] | None = None) -> dict:
    p5 = sum(1 for x in ranked[:5] if x in relevant) / 5
    r10 = sum(1 for x in ranked[:10] if x in relevant) / (len(relevant) or 1)
    rr = next((1 / (i + 1) for i, x in enumerate(ranked) if x in relevant), 0.0)
    return {"P@5": p5, "R@10": r10, "MRR": rr, "nDCG@10": ndcg(ranked, grade or {x: 2 for x in relevant})}


# ---------------- 文字查詢 ----------------

def text_eval(con, models: list[str], qs: list[dict]) -> tuple[list[str], dict]:
    lines = ["| 模型 | P@5 | R@10 | MRR | nDCG@10 | 平均秒數 |", "|---|---|---|---|---|---|"]
    by_type: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    summary = {}
    for m in models:
        e = Engine(con, m)
        label = "規則式（網站）" if e.vec is None else m
        acc = defaultdict(float)
        t0 = time.time()
        for x in qs:
            ranked = [r.id for r in e.search(x["q"], top_k=10).results]
            mt = metrics(ranked, x["rel"], x["grade"])
            for k, v in mt.items():
                acc[k] += v
            by_type[x["type"]][label].append(mt["nDCG@10"])
        sec = (time.time() - t0) / len(qs)
        row = {k: v / len(qs) for k, v in acc.items()}
        summary[label] = row
        lines.append(f"| {label} | {row['P@5']:.3f} | {row['R@10']:.3f} | {row['MRR']:.3f} | {row['nDCG@10']:.3f} | {sec:.2f} |")
    labels = list(summary)
    lines += ["", "依查詢類型的 nDCG@10：", "", "| 類型 | 題數 | " + " | ".join(labels) + " |", "|---|---|" + "---|" * len(labels)]
    for t, d in sorted(by_type.items(), key=lambda kv: -len(next(iter(kv[1].values())))):
        n = len(next(iter(d.values())))
        lines.append(f"| {t} | {n} | " + " | ".join(f"{np.mean(d[l]):.3f}" for l in labels) + " |")
    return lines, summary


# ---------------- 照片查詢（Image-to-Recipe） ----------------

def _jac(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def image_eval(con, models: list[str], per_dish: int = 3) -> tuple[list[str], dict]:
    from .lexicon import load
    lx = load()
    e = Engine(con, models[0] if models else "clip")
    dishes = {d.id: d for d in e.dishes}
    core = {d.id: {lx.parent.get(i, i) for i in d.core} for d in e.dishes}
    lines = ["| 模型 | 查詢照片數 | Top-1 | Top-5 | MRR | nDCG@10 | 清單同分類（只看外觀 → 加食材） | 清單食材相近度（只看外觀 → 加食材） |",
             "|---|---|---|---|---|---|---|---|"]
    summary = {}
    mix_a, mix_b = config.IMAGE_MIX
    for m in models:
        d = config.EMB_DIR / m
        if not (d / "photo.npy").exists():
            continue
        P = np.load(d / "photo.npy")
        RT = np.load(d / "recipe_text.npy")
        ids = json.loads((d / "ids.json").read_text(encoding="utf-8"))
        pdish = np.array(ids["photo_dish"])
        rdish = np.array(ids["recipe_dish"])
        # 每道台灣小吃最多取 per_dish 張、而且這道料理至少要有 2 張照片（扣掉查詢後還有照片可比）
        rows = defaultdict(list)
        for i, dd in enumerate(pdish):
            if dd in dishes and dishes[dd].scope == "台灣小吃":
                rows[dd].append(i)
        queries = [i for dd, rs in rows.items() if len(rs) >= 2 for i in rs[:per_dish]]
        if not queries:
            continue
        uniq = sorted(set(pdish.tolist()) | set(rdish.tolist()))
        col = {x: k for k, x in enumerate(uniq)}
        pcol = np.array([col[x] for x in pdish])
        rcol = np.array([col[x] for x in rdish])
        acc = defaultdict(float)
        cat_hit = ing_sum = n_list = 0
        cat2 = ing2 = n2 = 0
        for qi in queries:
            own = pdish[qi]
            sp = P @ P[qi]
            sp[qi] = -9
            best_p = np.full(len(uniq), -9.0)
            np.maximum.at(best_p, pcol, sp)
            best_r = np.full(len(uniq), -9.0)
            np.maximum.at(best_r, rcol, RT @ P[qi])
            has = best_p > -9
            score = np.where(has, mix_a * best_p + mix_b * np.where(best_r > -9, best_r, 0), -9)
            order = [uniq[k] for k in np.argsort(-score) if has[k]]
            grade = {own: 2}
            for x in order[:50]:
                if x != own and x in dishes and dishes[x].category == dishes[own].category and core[x] & core[own]:
                    grade[x] = 1
            mt = metrics(order, {own}, grade)
            acc["Top-1"] += order[0] == own
            acc["Top-5"] += own in order[:5]
            acc["MRR"] += mt["MRR"]
            acc["nDCG@10"] += mt["nDCG@10"]
            # 外觀相似清單（不含料理本身）：前 6 道
            sim_list = [x for x in order if x != own and x in dishes and dishes[x].scope == "台灣小吃"][:6]
            for x in sim_list:
                cat_hit += dishes[x].category == dishes[own].category
                ing_sum += _jac(core[x], core[own])
            n_list += len(sim_list)
            # 網站目前的做法：外觀分數 + 和前 5 名料理（依分數加權）的食材相近度與同分類
            vs = {uniq[k]: float(score[k]) for k in range(len(uniq)) if has[k]}
            top = order[:config.VISUAL_SOFT]
            w = np.exp(config.VISUAL_TAU * (np.array([vs[x] for x in top]) - vs[top[0]]))
            w = w / w.sum()
            def boosted(x):
                return vs[x] + sum(wk * (config.VISUAL_LAM * _jac(core.get(t, set()), core.get(x, set()))
                                         + config.VISUAL_MU * (t in dishes and x in dishes and dishes[t].category == dishes[x].category))
                                   for wk, t in zip(w, top))
            cand = [x for x in order[:120] if x != own and x in dishes and dishes[x].scope == "台灣小吃"]
            for x in sorted(cand, key=lambda x: -boosted(x))[:6]:
                cat2 += dishes[x].category == dishes[own].category
                ing2 += _jac(core[x], core[own])
                n2 += 1
        n = len(queries)
        row = {k: v / n for k, v in acc.items()}
        row.update({"清單同分類": cat_hit / max(n_list, 1), "清單食材相近度": ing_sum / max(n_list, 1),
                    "清單同分類_加食材": cat2 / max(n2, 1), "清單食材相近度_加食材": ing2 / max(n2, 1), "n": n})
        summary[m] = row
        lines.append(f"| {m} | {n} | {row['Top-1']:.3f} | {row['Top-5']:.3f} | {row['MRR']:.3f} | {row['nDCG@10']:.3f} | "
                     f"{row['清單同分類']:.3f} → {row['清單同分類_加食材']:.3f} | {row['清單食材相近度']:.3f} → {row['清單食材相近度_加食材']:.3f} |")
    return lines, summary


def run(models: list[str]) -> None:
    qs = load_queries()
    with db.session() as con:
        t_lines, t_sum = text_eval(con, models + ["rules"], qs)
        i_lines, i_sum = image_eval(con, models)
    from collections import Counter
    types = "、".join(f"{t} {n}" for t, n in Counter(x["type"] for x in qs).most_common())
    report = "\n".join([
        "# 檢索評估", "",
        f"## 文字查詢（{len(qs)} 題：{types}）", "",
        "相關程度分兩級：完全相關 2 分、部分相關 1 分。P@5、R@10、MRR 只算完全相關；nDCG@10 依分級計算。"
        "「規則式（網站）」不用向量，只靠字詞、食材與條件，和網站在瀏覽器裡的做法相同。", "",
        *t_lines, "",
        "## 照片查詢（Image-to-Recipe）", "",
        "留一法：每道台灣小吃最多取 3 張照片當查詢，比對時扣掉那張照片本身。正確答案是照片所屬的料理；"
        "同分類且有共同主要食材的料理算部分相關（nDCG 用）。清單同分類、清單食材相近度：不含料理本身的前 6 道。", "",
        *(i_lines if len(i_lines) > 2 else ["（沒有照片向量，略過）"]), "",
    ])
    (config.DATA / "eval" / "report.md").write_text(report, encoding="utf-8")
    (config.DATA / "eval" / "summary.json").write_text(json.dumps({"text": t_sum, "image": i_sum}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(report)
