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

from . import imgscore, config, db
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


def _name_matrix(con, emb_dir, uniq: list[str]):
    """料理名稱文字向量（「○○的特寫照片」），排成和 uniq 相同的順序；沒有就回傳 None。"""
    f = emb_dir / "dish_name.npy"
    if not f.exists():
        return None
    V = np.load(f)
    ids = [r[0] for r in con.execute("SELECT id FROM dish ORDER BY id")]
    if len(ids) != len(V):
        return None
    pos = {x: i for i, x in enumerate(ids)}
    N = np.zeros((len(uniq), V.shape[1]), np.float32)
    for k, x in enumerate(uniq):
        if x in pos:
            N[k] = V[pos[x]]
    return N


def method_compare(con, model: str = "clip", per_dish: int = 3) -> list[str]:
    """照片辨識的幾種算法比較（留一法，同一批查詢照片）。可以的話也試「整張＋中間放大」兩個向量平均當查詢。"""
    d = config.EMB_DIR / model
    if not (d / "photo.npy").exists():
        return []
    e = Engine(con, model)
    dishes = {x.id: x for x in e.dishes}
    P = np.load(d / "photo.npy"); RT = np.load(d / "recipe_text.npy")
    ids = json.loads((d / "ids.json").read_text(encoding="utf-8"))
    pdish = np.array(ids["photo_dish"]); rdish = np.array(ids["recipe_dish"]); pkey = ids.get("photo_key", [])
    rows = defaultdict(list)
    for i, dd in enumerate(pdish):
        if dd in dishes and dishes[dd].scope == "台灣小吃":
            rows[dd].append(i)
    queries = [i for dd, rs in rows.items() if len(rs) >= 2 for i in rs[:per_dish]]
    uniq = sorted(set(pdish.tolist()) | set(rdish.tolist()))
    col = {x: k for k, x in enumerate(uniq)}
    pcol = np.array([col[x] for x in pdish]); rcol = np.array([col[x] for x in rdish])
    sums = imgscore.class_sums(P, pcol, len(uniq))
    NV = _name_matrix(con, d, uniq)
    # 中間放大：裁掉四周各 10%，減少桌面、配菜（transformers 的處理器本來就會裁成正方形）
    crop = None
    if pkey:
        try:
            from PIL import Image
            from .embedding import Encoder
            imgs = []
            for qi in queries:
                im = Image.open(config.ROOT / pkey[qi]).convert("RGB")
                w_, h_ = im.size
                imgs.append(im.crop((int(w_ * .1), int(h_ * .1), int(w_ * .9), int(h_ * .9))))
            crop = Encoder(model).image(imgs)
        except Exception as ex:   # 沒有 torch 或照片檔
            print("略過放大裁切比較：", ex)
    variants = [("最像照片 0.8＋最像食譜文字 0.2（舊）", {"max": 0.8, "recipe": 0.2}, False),
                ("平均照片", {"mean": 1.0}, False),
                ("平均照片 0.8＋最像照片 0.2", {"mean": 0.8, "max": 0.2}, False),
                ("平均 0.7＋最像 0.2＋料理名稱 0.1", {"mean": 0.7, "max": 0.2, "name": 0.1}, False),
                ("平均 0.6＋最像 0.2＋料理名稱 0.2", {"mean": 0.6, "max": 0.2, "name": 0.2}, False),
                ("平均 0.7＋最像 0.2＋食譜文字 0.1", {"mean": 0.7, "max": 0.2, "recipe": 0.1}, False)]
    if crop is not None:
        variants += [("平均 0.8＋最像 0.2，查詢＝整張＋中間放大", {"mean": 0.8, "max": 0.2}, True),
                     ("平均 0.7＋最像 0.2＋名稱 0.1，查詢＝整張＋中間放大", {"mean": 0.7, "max": 0.2, "name": 0.1}, True)]
    lines = ["| 算法 | Top-1 | Top-5 | MRR |", "|---|---|---|---|"]
    for label, w, tta in variants:
        t1 = t5 = mrr = 0.0
        for k, qi in enumerate(queries):
            q = P[qi]
            if tta:
                q = q + crop[k]; q = q / np.linalg.norm(q)
            s = imgscore.scores(q, P, pcol, len(uniq), sums, RT, rcol, NV, w=w, exclude=qi)
            r = int((s > s[pcol[qi]]).sum())
            t1 += r == 0; t5 += r < 5; mrr += 1 / (r + 1)
        n = len(queries)
        lines.append(f"| {label} | {t1 / n:.3f} | {t5 / n:.3f} | {mrr / n:.3f} |")
    # 照片分類層（tsfe/photoclf.py）：LDA 要用其他照片訓練，所以改用 5 份交叉驗證（每道料理的照片分 5 份，
    # 輪流拿 1 份當查詢），原本的算法也用同樣的分組重算一次，數字才能比
    try:
        from . import photoclf
        from .export_web import dish_text_matrix
        query = np.array([dd in dishes and dishes[dd].scope == "台灣小吃" for dd in pdish])
        Pn = P / np.clip(np.linalg.norm(P, axis=1, keepdims=True), 1e-9, None)
        T = dish_text_matrix(d, ids, uniq, P.shape[1])
        cv = photoclf.cross_validate(Pn, pcol, len(uniq), query, T)
        base = photoclf.baseline_cv(Pn, pcol, len(uniq), query)
        b = cv["best"]
        lines += ["", f"#### 照片分類層（5 份交叉驗證，查詢照片 {b['n_queries']} 張{'' if T is not None else '；還沒有英文描述向量'}）", "",
                  *photoclf.report_lines(cv, base), "",
                  f"選用：收縮 {b['shrink']}、英文描述權重 {b['text_w']}；機率 ≥ {b['conf']} 時算有把握"
                  f"（{b['conf_share']:.1%} 的照片，其中猜對 {b['conf_acc'] or 0:.1%}）。"]
    except Exception as ex:
        print("照片分類層評估失敗：", ex)
    return lines


def image_eval(con, models: list[str], per_dish: int = 3) -> tuple[list[str], dict]:
    from .lexicon import load
    lx = load()
    e = Engine(con, models[0] if models else "clip")
    dishes = {d.id: d for d in e.dishes}
    core = {d.id: {lx.parent.get(i, i) for i in d.core} for d in e.dishes}
    lines = ["| 模型 | 查詢照片數 | Top-1 | Top-5 | MRR | nDCG@10 | 清單同分類（只看外觀 → 加食材） | 清單食材相近度（只看外觀 → 加食材） |",
             "|---|---|---|---|---|---|---|---|"]
    summary = {}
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
        sums = imgscore.class_sums(P, pcol, len(uniq))
        NV = _name_matrix(con, d, uniq)
        for qi in queries:
            own = pdish[qi]
            score = imgscore.scores(P[qi], P, pcol, len(uniq), sums, RT, rcol, NV, exclude=qi)
            has = score > -9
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
        m = config.BROWSER_MODEL
        m_lines = method_compare(con, m) if m in models else []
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
        *(["### 照片辨識算法比較（CLIP，同一批查詢照片）", "",
           f"網站目前用的權重：{config.IMAGE_W}。", "", *m_lines, ""] if m_lines else []),
    ])
    (config.DATA / "eval" / "report.md").write_text(report, encoding="utf-8")
    (config.DATA / "eval" / "summary.json").write_text(json.dumps({"text": t_sum, "image": i_sum}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(report)
