"""以圖找圖的評估擴充，只用網站已經匯出的 docs/data，不需要資料庫、照片檔或模型。

1. 照片 → 照片（instance-level 檢索）：一張照片當查詢，看同一道料理的其他照片排在多前面。
2. dev／test 切分：依「料理」切一半，權重只用 dev 的查詢挑，數字只報 test。
3. 通道消融與融合方式（全域縮放、min-max、z-score、RRF）：照片 → 料理。
4. 文字＋照片混合搜尋的 alpha 掃描：直接跑網站的 docs/assets/app.js（tools/hybrid_eval.mjs，需要 node）。

查詢那張照片（和同一份的其他查詢照片）不會出現在資料庫、平均照片或分類層的訓練資料裡（5 份交叉驗證，同 photoclf.folds）。

  python -m tsfe image-eval [--old-ref 80bb85c]     # --old-ref：從這個 git 版本（換模型前的 main）取 ViT-B/32 的向量當對照
輸出 data/eval/image_retrieval.md、image_retrieval.json。
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import config, photoclf
from .evaluate import load_queries, ndcg

DATA = config.ROOT / "docs" / "data"
CH = ["平均照片", "最像照片", "分類層（LDA）", "料理描述", "食材", "分類"]
SEED = 0
l2 = lambda x: x / np.clip(np.linalg.norm(x, axis=-1, keepdims=True), 1e-9, None)


# ---------------- 資料 ----------------
def _read(name: str, ref: str | None = None) -> bytes:
    if ref:
        return subprocess.check_output(["git", "show", f"{ref}:docs/data/{name}"], cwd=config.ROOT)
    return (DATA / name).read_bytes()


def load_vecs(ref: str | None = None):
    pj = json.loads(_read("photos.json", ref))
    V = np.frombuffer(_read("photo_vecs.bin", ref), np.int8).reshape(-1, pj["dim"]).astype(np.float32)
    return pj["items"], l2(V), pj["model"]


def core_sets(dishes: dict, cls: list[str]) -> list[set]:
    """主要食材：歸到上位食材、去掉常備調料（同 app.js 的 coreP）。"""
    parent = json.loads(_read("ingredients.json")).get("parent", {})
    pantry = set(json.loads(_read("meta.json"))["pantry"])
    return [{parent.get(i, i) for i in dishes[c]["core"] if i not in pantry} for c in cls]


def ranks(Z: np.ndarray, truth: np.ndarray) -> np.ndarray:
    """正確答案的名次；同分取平均名次（「分類」通道整類同分，若都當成第 1 名會嚴重高估）。"""
    own = Z[np.arange(len(Z)), truth][:, None]
    return 1 + (Z > own).sum(1) + ((Z == own).sum(1) - 1) / 2


def rank_stats(rk: np.ndarray) -> dict:
    return {"Top-1": float((rk == 1).mean()), "Top-5": float((rk <= 5).mean()), "MRR": float((1 / rk).mean())}


def boot(diff: np.ndarray, group: np.ndarray, n: int = 2000) -> tuple[float, float]:
    """成對差的 95% 信賴區間；以料理（或題目）為單位重抽，因為同一道菜的照片彼此相關。"""
    g, inv = np.unique(group, return_inverse=True)
    s, c = np.bincount(inv, diff), np.bincount(inv)
    pick = np.random.default_rng(SEED).integers(0, len(g), (n, len(g)))
    return tuple(float(x) for x in np.percentile(s[pick].sum(1) / c[pick].sum(1), [2.5, 97.5]))


def split_dishes(y: np.ndarray, q: np.ndarray, dishes: dict, cls: list[str]) -> np.ndarray:
    """每個分類內把料理隨機分一半給 dev；回傳每個類別是不是 dev。"""
    rng = np.random.default_rng(SEED)
    dev = np.zeros(len(cls), bool)
    by: dict[str, list[int]] = {}
    for c in np.unique(y[q]):
        by.setdefault(dishes[cls[c]]["category"], []).append(int(c))
    carry = 0
    for cat in sorted(by):
        idx = rng.permutation(by[cat])
        k = (len(idx) + carry) // 2
        carry = (len(idx) + carry) % 2
        dev[idx[:k]] = True
    return dev


# ---------------- 1. 照片 → 照片 ----------------
def photo_to_photo(P, y, q, f, n_cls, how: str, shrink: float = 0.7, lam: float = 0.0, a: float = 1.0) -> dict:
    """how：cos 原始相似度；center 減平均；lda 再用共用的類內共變異數白化（分類層的同一個矩陣，只用其他份估）。
    lam > 0：照片相似度再加上 lam ×（那張照片所屬料理的分類層機率）。"""
    ap, r5, r10, h1 = (np.zeros(len(q)) for _ in range(4))
    for j in range(config.PHOTO_CLF["folds"]):
        tr, sel = f != j, np.where(f[q] == j)[0]
        g = P[tr].mean(0)
        X = P if how == "cos" else l2(P - g)
        prob = None
        if how == "lda" or lam:
            m = photoclf.fit(P[tr], y[tr], n_cls, shrink)
            if lam:
                z = photoclf.lda_logits(P[q[sel]], m)
                prob = photoclf.softmax(np.where(np.isfinite(z), a * z, -1e9))
        if how == "lda":
            mu = np.zeros((n_cls, X.shape[1])); np.add.at(mu, y[tr], X[tr]); mu /= np.clip(np.bincount(y[tr], minlength=n_cls)[:, None], 1, None)
            D = X[tr] - mu[y[tr]]
            S = D.T @ D / len(D); d = len(S)
            S = (1 - shrink) * S + shrink * np.trace(S) / d * np.eye(d)
            X = l2(X @ np.linalg.cholesky(np.linalg.inv(S)))
        sim = X[q[sel]] @ X.T
        if prob is not None:
            sim = sim + lam * prob[:, y]
        for i, s in zip(sel, sim):
            s = s.copy(); s[q[i]] = -np.inf
            rel = (y == y[q[i]])[np.argsort(-s)[:-1]]
            pos = np.flatnonzero(rel)
            ap[i] = (np.arange(1, len(pos) + 1) / (pos + 1)).mean()
            r5[i], r10[i], h1[i] = rel[:5].sum() / min(len(pos), 5), rel[:10].sum() / min(len(pos), 10), rel[0]
    return {"MAP": ap, "R@5": r5, "R@10": r10, "第 1 張同料理": h1}


# ---------------- 3. 照片 → 料理的通道 ----------------
def channels(P, y, q, f, n_cls, T, core, cat, shrink) -> np.ndarray:
    Z = np.zeros((len(q), n_cls, len(CH)), np.float32)
    jac = np.array([[len(a & b) / len(a | b) if a | b else 0.0 for b in core] for a in core], np.float32)
    same = (cat[:, None] == cat[None]).astype(np.float32)
    for j in range(config.PHOTO_CLF["folds"]):
        tr, sel = np.where(f != j)[0], np.where(f[q] == j)[0]
        Q = P[q[sel]]
        M = np.zeros((n_cls, P.shape[1]), np.float32); np.add.at(M, y[tr], P[tr])
        Z[sel, :, 0] = Q @ l2(M).T
        s = Q @ P[tr].T
        mx = np.full((n_cls, len(sel)), -1.0, np.float32); np.maximum.at(mx, y[tr], s.T)
        Z[sel, :, 1] = mx.T
        z = photoclf.lda_logits(Q, photoclf.fit(P[tr], y[tr], n_cls, shrink))
        Z[sel, :, 2] = np.where(np.isfinite(z), z, z[np.isfinite(z)].min())
    Z[:, :, 3] = P[q] @ T.T
    # 食材、分類：網站「外觀相似」清單的算法。外觀前 5 名依分數加權當作「這張照片大概是什麼」，再看每道候選和它們多接近
    base = 0.8 * Z[:, :, 0] + 0.2 * Z[:, :, 1]
    top = np.argsort(-base, 1)[:, :config.VISUAL_SOFT]
    tb = np.take_along_axis(base, top, 1)
    w = photoclf.softmax(config.VISUAL_TAU * tb)
    Z[:, :, 4] = np.einsum("qk,qkc->qc", w, jac[top])
    Z[:, :, 5] = np.einsum("qk,qkc->qc", w, same[top])
    return Z


def normalise(Z: np.ndarray, how: str, dev: np.ndarray) -> np.ndarray:
    if how == "全域縮放":   # 每個通道除以 dev 查詢的平均標準差；不看單一查詢的分數分布
        return (Z - Z.mean(1, keepdims=True)) / np.clip(Z[dev].std(1).mean(0), 1e-9, None)
    if how == "min-max":
        lo = Z.min(1, keepdims=True)
        return (Z - lo) / np.clip(Z.max(1, keepdims=True) - lo, 1e-9, None)
    if how == "z-score":
        return (Z - Z.mean(1, keepdims=True)) / np.clip(Z.std(1, keepdims=True), 1e-9, None)
    # RRF：1 / (60 + 名次)；同分給相同（平均）名次，食材與分類通道有很多同分
    from scipy.stats import rankdata
    return (61 / (60 + rankdata(-Z, axis=1))).astype(np.float32)


def weight_grid(k: int, n: int = 600) -> np.ndarray:
    """所有融合方式共用同一組候選權重：單一通道、平均、隨機（Dirichlet 0.5，涵蓋偏重少數通道的組合）。"""
    return np.vstack([np.eye(k), np.full((1, k), 1 / k), np.random.default_rng(SEED).dirichlet(np.full(k, .5), n)])


def tune(N: np.ndarray, truth: np.ndarray, use: list[int]) -> np.ndarray:
    best = (-1.0, None)
    X = N[:, :, use]
    for w in weight_grid(len(use)):
        m = float((1 / ranks(X @ w.astype(np.float32), truth)).mean())
        if m > best[0] + 1e-9:
            best = (m, w)
    w = np.zeros(N.shape[2], np.float32); w[use] = best[1]
    return w


# ---------------- 4. 混合搜尋 ----------------
def hybrid(Z, q, y, cls, dishes) -> dict:
    """每題文字查詢配上「完全相關」料理的照片（每道最多 2 張）。期望結果：那道料理本身 3 分、完全相關 2 分、部分相關 1 分。"""
    ci = {c: i for i, c in enumerate(cls)}
    cases = []
    for k, x in enumerate(load_queries()):
        for d in sorted(x["rel"]):
            for r in np.where(y[q] == ci.get(d, -1))[0][:2]:
                s = 0.8 * Z[r, :, 0] + 0.2 * Z[r, :, 1]
                cases.append({"q": x["q"], "k": k, "type": x["type"], "target": d, "grade": {**x["grade"], d: 3},
                              "img": {c: round(float(v), 5) for c, v in zip(cls, s)}})
    alphas = [round(a, 2) for a in np.arange(0, 1.01, 0.1)]
    with tempfile.TemporaryDirectory() as td:
        a, b = Path(td) / "in.json", Path(td) / "out.json"
        a.write_text(json.dumps({"alphas": alphas, "cases": [{"q": c["q"], "img": c["img"]} for c in cases]}), encoding="utf-8")
        subprocess.run(["node", str(config.ROOT / "tools/hybrid_eval.mjs"), str(a), str(b)], check=True)
        res = json.loads(b.read_text(encoding="utf-8"))      # [案例][alpha] → 前 10 名料理編號
    nd = np.array([[ndcg(r, c["grade"]) for r in rs] for c, rs in zip(cases, res)])
    tg = np.array([[1 / (r.index(c["target"]) + 1) if c["target"] in r else 0.0 for r in rs] for c, rs in zip(cases, res)])
    tx = np.array([[ndcg(r, {**c["grade"], c["target"]: 2}) for r in rs] for c, rs in zip(cases, res)])
    k = np.array([c["k"] for c in cases])
    # 每題文字查詢權重相同（有些題目的答案多、照片也多）；依題型輪流分 dev／test
    qk = np.unique(k); avg = lambda M: np.array([M[k == i].mean(0) for i in qk])
    typ = [next(c["type"] for c in cases if c["k"] == i) for i in qk]
    order = sorted(range(len(qk)), key=lambda i: (typ[i], i))
    dev = np.zeros(len(qk), bool); dev[order[::2]] = True
    return {"alphas": alphas, "n_cases": len(cases), "ndcg": avg(nd), "target": avg(tg), "text": avg(tx), "dev": dev, "qk": qk}


# ---------------- 報告 ----------------
def run(old_ref: str | None = None) -> str:
    dishes = {d["id"]: d for d in json.loads(_read("dishes.json"))}
    items, P, model = load_vecs()
    cls = sorted({x["dish"] for x in items}); ci = {c: i for i, c in enumerate(cls)}
    y = np.array([ci[x["dish"]] for x in items]); n = len(cls)
    f = photoclf.folds(y, config.PHOTO_CLF["folds"])
    snack = np.array([dishes[c]["scope"] == "台灣小吃" for c in cls])
    q = np.where((f >= 0) & snack[y])[0]
    dev_c = split_dishes(y, q, dishes, cls); dev = dev_c[y[q]]; test = ~dev
    truth, grp = y[q], y[q]
    out: dict = {"model": model, "photos": len(P), "queries": len(q), "dev": int(dev.sum()), "test": int(test.sum())}
    L = ["# 以圖找圖評估", "",
         f"模型：{model}。照片 {len(P)} 張、{n} 道料理；查詢是台灣小吃照片 {len(q)} 張。"
         f"依料理切成 dev（{len(np.unique(grp[dev]))} 道、{dev.sum()} 張）和 test（{len(np.unique(grp[test]))} 道、{test.sum()} 張）："
         "**權重與參數只用 dev 挑，下面的數字都是 test**。括號是和對照列的差的 95% 信賴區間（以料理為單位重抽 2,000 次）。", "",
         "限制：網站照片已用同一個模型過濾掉離群和放錯料理的照片，所以數字會比拿任意照片來測樂觀；查詢用 float32 模型的向量，瀏覽器的 q8 模型會再低一些（見 chinese_clip_web.md）；網站分類層的參數當初是用全部照片交叉驗證挑的，對照列略占便宜。", ""]

    # 1
    L += ["## 1. 照片 → 照片（instance-level 檢索）", "",
          f"一張照片當查詢，在其他 {len(P) - 1} 張裡排名，同一道料理的照片算正確（平均每道 {np.mean([(y == t).sum() - 1 for t in truth]):.1f} 張）。", "",
          "| 排序方式 | MAP | R@5 | R@10 | 第 1 張同料理 | MAP 差 |", "|---|---|---|---|---|---|"]
    base = photo_to_photo(P, y, q, f, n, "cos")
    def row(label, r, ref=None, use=test):
        g = grp[use]
        d = "–" if ref is None else "{:+.3f}（{:+.3f}～{:+.3f}）".format((r["MAP"] - ref["MAP"])[use].mean(), *boot((r["MAP"] - ref["MAP"])[use], g))
        out.setdefault("photo_to_photo", {})[label] = {k: float(v[use].mean()) for k, v in r.items()}
        return f"| {label} | " + " | ".join(f"{v[use].mean():.3f}" for v in r.values()) + f" | {d} |"
    L.append(row("原始相似度（cosine，目前）", base))
    L.append(row("減掉平均照片再比", photo_to_photo(P, y, q, f, n, "center"), base))
    cand = {s: photo_to_photo(P, y, q, f, n, "lda", s) for s in (0.3, 0.5, 0.7, 0.9)}
    s = max(cand, key=lambda k: cand[k]["MAP"][dev].mean())
    L.append(row(f"白化（LDA 空間，收縮 {s}）", cand[s], base))
    cj = json.loads(_read("photo_clf.json"))
    cand2 = {(h, lam): photo_to_photo(P, y, q, f, n, h, s, lam, cj["a"]) for h in ("center", "lda") for lam in (0.2, 0.5, 1.0, 2.0, 4.0, 8.0)}
    b2 = max(cand2, key=lambda k: cand2[k]["MAP"][dev].mean())
    L.append(row(f"{'白化' if b2[0] == 'lda' else '減平均'}＋{b2[1]} × 分類層機率", cand2[b2], base))
    if old_ref:
        oi, OP, om = load_vecs(old_ref)
        pos = {x["url"]: i for i, x in enumerate(oi) if x["url"]}
        keep = [i for i, x in enumerate(items) if x["url"] in pos and oi[pos[x["url"]]]["dish"] == x["dish"]]
        yy = y[keep]; ff = photoclf.folds(yy, config.PHOTO_CLF["folds"])
        qq = np.where((ff >= 0) & snack[yy])[0]; tt = ~dev_c[yy[qq]]
        a = photo_to_photo(OP[[pos[items[i]["url"]] for i in keep]], yy, qq, ff, n, "cos")
        b = photo_to_photo(P[keep], yy, qq, ff, n, "cos")
        dm = (b["MAP"] - a["MAP"])[tt]; lo, hi = boot(dm, yy[qq][tt])
        out["old_vs_new"] = {"old": float(a["MAP"][tt].mean()), "new": float(b["MAP"][tt].mean()), "ci": [lo, hi], "photos": len(keep)}
        L += ["", f"換模型前後（兩邊都有的 {len(keep)} 張照片，原始相似度）：{om} MAP {a['MAP'][tt].mean():.3f}、第 1 張同料理 {a['第 1 張同料理'][tt].mean():.3f} → "
              f"{model} MAP {b['MAP'][tt].mean():.3f}、{b['第 1 張同料理'][tt].mean():.3f}（MAP 差 {dm.mean():+.3f}，{lo:+.3f}～{hi:+.3f}）。"]

    # 3
    T = np.frombuffer(_read("dish_text_vecs.bin"), np.int8).reshape(-1, cj["dim"]).astype(np.float32)
    T = l2(T[[cj["dish"].index(c) for c in cls]])
    core, cat = core_sets(dishes, cls), np.array([dishes[c]["category"] for c in cls])
    shr = {}
    for sh in (0.5, 0.6, 0.7, 0.8):
        shr[sh] = channels(P, y, q, f, n, T, core, cat, sh)
    sh = max(shr, key=lambda k: (1 / ranks(shr[k][dev][:, :, 2], truth[dev])).mean())
    Z = shr[sh]
    rr = lambda S: 1 / ranks(S, truth)
    site_img = 0.8 * Z[:, :, 0] + 0.2 * Z[:, :, 1]
    site_sh = json.loads(_read("meta.json"))["visual"]["clf"]["shrink"]
    site_clf = cj["a"] * shr[site_sh][:, :, 2] + cj["c"] * 100 * Z[:, :, 3]
    def drow(label, S, ref=None, extra=""):
        rk = ranks(S, truth); st = rank_stats(rk[test]); out.setdefault("photo_to_dish", {})[label] = st
        d = "–" if ref is None else "{:+.3f}（{:+.3f}～{:+.3f}）".format((1 / rk - ref)[test].mean(), *boot((1 / rk - ref)[test], grp[test]))
        return f"| {label} | {st['Top-1']:.3f} | {st['Top-5']:.3f} | {st['MRR']:.3f} | {d} |{extra}"
    ref = rr(site_clf)
    L += ["", "## 2. 照片 → 料理：融合方式", "",
          f"六個通道：{'、'.join(CH)}。分類層的收縮（{sh}）和融合權重都用 dev 挑，四種方式試同一組 {len(weight_grid(len(CH)))} 個權重。", "",
          "| 方法 | Top-1 | Top-5 | MRR | 和網站「猜是哪道菜」的 MRR 差 |", "|---|---|---|---|---|",
          drow("網站：外觀分數（平均 0.8＋最像 0.2）", site_img, ref),
          drow("網站：猜是哪道菜（分類層＋料理描述）", site_clf)]
    fus, W = {}, {}
    for how in ("全域縮放", "min-max", "z-score", "RRF"):
        N = normalise(Z, how, dev); W[how] = tune(N[dev], truth[dev], list(range(len(CH)))); fus[how] = N
        L.append(drow(f"六通道，{how}", N @ W[how], ref))
    L += ["", "dev 挑出的權重：", "", "| 方式 | " + " | ".join(CH) + " | dev MRR |", "|---" * (len(CH) + 2) + "|"]
    dm = {h: float(rr(fus[h] @ W[h])[dev].mean()) for h in fus}
    L += [f"| {h} | " + " | ".join(f"{v:.2f}" for v in W[h]) + f" | {dm[h]:.3f} |" for h in fus]
    best = max(dm, key=dm.get); N = fus[best]; full = rr(N @ W[best])
    out["fusion"] = {"best_on_dev": best, "weights": {h: [round(float(v), 3) for v in w] for h, w in W.items()}, "dev_MRR": dm, "shrink": sh}

    L += ["", f"## 3. 通道消融（{best}，dev 最好的方式）", "", "拿掉一個通道後，權重用 dev 重新挑。", "",
          "| 通道 | 只用這個通道 MRR | 拿掉後 Top-1 | 拿掉後 Top-5 | 拿掉後 MRR | 和六通道的 MRR 差 |", "|---|---|---|---|---|---|"]
    for k, c in enumerate(CH):
        S = N @ tune(N[dev], truth[dev], [i for i in range(len(CH)) if i != k])
        rk = ranks(S, truth); st = rank_stats(rk[test]); d = (1 / rk - full)[test]; lo, hi = boot(d, grp[test])
        solo = float(rr(Z[:, :, k])[test].mean())
        out.setdefault("ablation", {})[c] = {"solo_MRR": solo, "without": st, "diff": float(d.mean()), "ci": [lo, hi]}
        L.append(f"| {c} | {solo:.3f} | {st['Top-1']:.3f} | {st['Top-5']:.3f} | {st['MRR']:.3f} | {d.mean():+.3f}（{lo:+.3f}～{hi:+.3f}） |")

    # 外觀分數自己的權重
    L += ["", "## 4. 外觀分數的權重（平均照片 w、最像照片 1 − w）", "", "| w | dev MRR | test MRR |", "|---|---|---|"]
    ws = [round(x, 1) for x in np.arange(0, 1.01, 0.1)]
    ms = [rr(w * Z[:, :, 0] + (1 - w) * Z[:, :, 1]) for w in ws]
    bw = int(np.argmax([m[dev].mean() for m in ms]))
    L += [f"| {w}{'（dev 最好）' if i == bw else '（網站）' if w == 0.8 else ''} | {m[dev].mean():.3f} | {m[test].mean():.3f} |" for i, (w, m) in enumerate(zip(ws, ms))]
    d = (ms[bw] - ms[8])[test]; lo, hi = boot(d, grp[test])
    out["appearance_w"] = {"best": ws[bw], "diff_vs_0.8": float(d.mean()), "ci": [lo, hi]}
    L += ["", f"dev 最好的 w = {ws[bw]}，在 test 上和網站的 0.8 相差 {d.mean():+.4f}（{lo:+.4f}～{hi:+.4f}）。"]

    # 5
    h = hybrid(Z, q, y, cls, dishes); A, dv = h["alphas"], h["dev"]; te = ~dv
    ba = int(np.argmax(h["ndcg"][dv].mean(0))); cur = A.index(0.5)
    d = (h["ndcg"][:, ba] - h["ndcg"][:, cur])[te]; lo, hi = boot(d, h["qk"][te])
    out["hybrid"] = {"best_alpha": A[ba], "n_cases": h["n_cases"], "diff_vs_0.5": float(d.mean()), "ci": [lo, hi],
                     "test_ndcg": [round(float(v), 4) for v in h["ndcg"][te].mean(0)]}
    L += ["", "## 5. 文字＋照片混合搜尋的 alpha", "",
          f"{len(h['qk'])} 題文字查詢，各配上正確答案料理的照片（共 {h['n_cases']} 組，每題權重相同；dev {dv.sum()} 題、test {te.sum()} 題）。"
          "直接跑網站的搜尋程式，文字權重 0.7 × (1 − alpha)、照片權重 0.7 × alpha，食材權重固定 0.3；網站目前 alpha = 0.5。"
          "綜合 nDCG：照片那道料理 3 分、文字的完全相關 2 分、部分相關 1 分。照片和文字是事後配對的，不是真實使用者的查詢，題數也少，只能看趨勢。", "",
          "| alpha（照片比重） | dev 綜合 nDCG@10 | test 綜合 nDCG@10 | test 照片那道料理的 MRR | test 只看文字答案 nDCG@10 |", "|---|---|---|---|---|"]
    L += [f"| {a}{'（dev 最好）' if i == ba else ''}{'（網站）' if i == cur else ''} | {h['ndcg'][dv].mean(0)[i]:.3f} | {h['ndcg'][te].mean(0)[i]:.3f} | {h['target'][te].mean(0)[i]:.3f} | {h['text'][te].mean(0)[i]:.3f} |" for i, a in enumerate(A)]
    L += ["", f"dev 最好的 alpha = {A[ba]}，test 綜合 nDCG 和 0.5 相差 {d.mean():+.3f}（{lo:+.3f}～{hi:+.3f}）。", ""]
    (config.DATA / "eval" / "image_retrieval.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    rep = "\n".join(L)
    (config.DATA / "eval" / "image_retrieval.md").write_text(rep, encoding="utf-8")
    print(rep)
    return rep
