"""照片分類層：照片 → 料理（網站 docs/assets/app.js 的 T.photoProbs 用同樣的算法）。

原本的做法是拿上傳照片和每道料理的「平均照片」比相似度（tsfe/imgscore.py）。這裡在同一組 CLIP 向量上多加兩件事：

1. LDA 線性分類器：每道料理一個平均向量，所有料理共用一個共變異數矩陣（往單位矩陣收縮 shrink）。
   等於先把「碗盤、光線、背景」這些所有料理都會變動的方向壓低，再比平均照片。
   每道料理只有 5～8 張照片，邏輯迴歸這類要學很多參數的分類器學不起來，LDA 只多估一個共用矩陣，比較穩。
   向量先減掉所有照片的平均再正規化（CLIP 向量都擠在同一個方向附近，減掉後料理之間的差異比較明顯）。
2. 英文描述（data/seed/dish_en.csv）：每道料理一句英文外觀描述，CLIP 文字向量和照片比（零樣本）。
   CLIP 的文字端只懂英文，原本「○○的特寫照片」機器翻譯後常常不對（肉圓 → meat circle）。

分數 = a × LDA 分數 + c × 100 × cos(照片, 英文描述)，softmax 後就是「這張照片是哪道菜」的機率。
shrink、英文描述權重與 a、c 由交叉驗證挑（每道料理的照片分成 5 份，輪流拿 1 份當查詢、其他 4 份訓練）。
"""
from __future__ import annotations

import numpy as np

from . import config


def _l2(x: np.ndarray) -> np.ndarray:
    return x / np.clip(np.linalg.norm(x, axis=-1, keepdims=True), 1e-9, None)


def fit(P: np.ndarray, y: np.ndarray, n_cls: int, shrink: float) -> dict:
    """P：照片向量（已正規化），y：每張照片的料理欄位（0..n_cls-1）。回傳 {W, b, g}；沒有照片的料理 b = -inf。"""
    g = P.mean(0)
    X = _l2(P - g)
    cnt = np.bincount(y, minlength=n_cls)
    mu = np.zeros((n_cls, X.shape[1]), np.float64)
    np.add.at(mu, y, X)
    mu /= np.clip(cnt[:, None], 1, None)
    Xc = X - mu[y]
    d = X.shape[1]
    sig = Xc.T @ Xc / max(len(X), 1)
    sig = (1 - shrink) * sig + shrink * (np.trace(sig) / d) * np.eye(d)
    W = np.linalg.solve(sig, mu.T).T                     # n_cls × d
    b = -0.5 * np.sum(mu * W, 1)
    b[cnt == 0] = -np.inf
    return {"W": W.astype(np.float32), "b": b.astype(np.float32), "g": g.astype(np.float32)}


def lda_logits(Q: np.ndarray, m: dict) -> np.ndarray:
    return _l2(Q - m["g"]) @ m["W"].T + m["b"]


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(-1, keepdims=True)


def folds(y: np.ndarray, k: int, seed: int = 0) -> np.ndarray:
    """每道料理的照片輪流分到 k 份（只有 1 張照片的料理，那張永遠在訓練組）。"""
    rng = np.random.default_rng(seed)
    f = np.full(len(y), -1)
    for c in np.unique(y):
        idx = np.where(y == c)[0]
        if len(idx) < 2:
            continue
        rng.shuffle(idx)
        f[idx] = (np.arange(len(idx)) + rng.integers(k)) % k
    return f


def _rank_stats(Z: np.ndarray, truth: np.ndarray) -> dict:
    own = Z[np.arange(len(Z)), truth]
    r = (Z > own[:, None]).sum(1)
    return {"Top-1": float(np.mean(r == 0)), "Top-5": float(np.mean(r < 5)), "MRR": float(np.mean(1 / (r + 1)))}


def _nll(Z: np.ndarray, truth: np.ndarray) -> float:
    z = Z - Z.max(1, keepdims=True)
    return float(np.mean(np.log(np.exp(z).sum(1)) - z[np.arange(len(z)), truth]))


def cross_validate(P: np.ndarray, y: np.ndarray, n_cls: int, query: np.ndarray, T: np.ndarray | None = None,
                   k: int | None = None, shrinks=None, text_ws=None) -> dict:
    """交叉驗證挑參數。query：哪些照片要當查詢（例如只算台灣小吃）。T：每道料理的英文描述向量（n_cls × d，沒有就 None）。
    回傳 {"best": {...參數與 a、c、conf...}, "rows": [(標籤, 指標), ...]}。"""
    cfg = config.PHOTO_CLF
    k = k or cfg["folds"]
    shrinks = shrinks or cfg["shrink_grid"]
    text_ws = text_ws if text_ws is not None else (cfg["text_grid"] if T is not None else [0.0])
    f = folds(y, k)
    q = np.where((f >= 0) & query)[0]
    if not len(q):
        return {"best": None, "rows": []}
    truth = y[q]
    # 每個 shrink 的 LDA 分數（每份查詢用其他份訓練）
    lda = {}
    for s in shrinks:
        Z = np.zeros((len(q), n_cls), np.float32)
        for j in range(k):
            tr = f != j
            m = fit(P[tr], y[tr], n_cls, s)
            sel = f[q] == j
            Z[sel] = lda_logits(P[q[sel]], m)
        lda[s] = Z
    txt = 100 * (P[q] @ T.T) if T is not None else np.zeros((len(q), n_cls), np.float32)
    rows = []
    best = None
    for s in shrinks:
        Zl = lda[s]
        fin = np.isfinite(Zl)
        Zl0 = np.where(fin, Zl, -1e9)
        # LDA 分數的溫度：讓機率不要過度自信（交叉驗證的負對數概似最小）
        temps = np.geomspace(0.1, 1000, 60)
        tau = min(temps, key=lambda t: _nll(np.where(fin, Zl / t, -1e9), truth))
        for w in text_ws:
            Z = np.where(fin, Zl / tau + w * txt, -1e9)
            st = _rank_stats(Z, truth)
            rows.append((s, w, st))
            if best is None or st["MRR"] > best["stats"]["MRR"] + 1e-9:
                best = {"shrink": s, "text_w": w, "tau": float(tau), "stats": st, "Z": Z}
    # 最後整體再調一次溫度，機率才能拿來判斷「有沒有把握」
    Z = best.pop("Z")
    temps = np.geomspace(0.2, 5, 30)
    t2 = min(temps, key=lambda t: _nll(Z / t, truth))
    p = softmax(Z / t2)
    top = p.max(1)
    hit = p.argmax(1) == truth
    conf = 0.9
    for th in np.round(np.arange(0.05, 0.95, 0.01), 2):   # 機率 ≥ th 時，猜對比例至少 PHOTO_CLF["confident_acc"]
        sel = top >= th
        if sel.sum() >= 20 and hit[sel].mean() >= cfg["confident_acc"]:
            conf = float(th)
            break
    # 網站與匯出用的公式：機率 = softmax(a × LDA 分數 + c × 100 × cos)；txt 已經是 100 × cos，所以 c 不再乘 100
    a, c = 1 / (best["tau"] * t2), best["text_w"] / t2
    Zl = lda[best["shrink"]]
    fin = np.isfinite(Zl)
    assert np.allclose((a * Zl + c * txt)[fin], (Z / t2)[fin], rtol=1e-4, atol=1e-3), "照片分類層：匯出的 a、c 和交叉驗證的分數對不上"
    best.update({"a": float(a), "c": float(c), "conf": conf,
                 "conf_share": float((top >= conf).mean()), "conf_acc": float(hit[top >= conf].mean()) if (top >= conf).any() else None,
                 "n_queries": int(len(q)), "folds": k})
    return {"best": best, "rows": rows}


def baseline_cv(P: np.ndarray, y: np.ndarray, n_cls: int, query: np.ndarray, k: int | None = None) -> dict:
    """原本的「平均照片 0.8＋最像照片 0.2」用同樣的分組算一次，方便比較。"""
    from . import imgscore
    k = k or config.PHOTO_CLF["folds"]
    f = folds(y, k)
    q = np.where((f >= 0) & query)[0]
    Z = np.zeros((len(q), n_cls), np.float32)
    for j in range(k):
        tr = np.where(f != j)[0]
        sums = imgscore.class_sums(P[tr], y[tr], n_cls)
        for i in np.where(f[q] == j)[0]:
            Z[i] = imgscore.scores(P[q[i]], P[tr], y[tr], n_cls, sums)
    return _rank_stats(Z, y[q])


def report_lines(cv: dict, base: dict | None) -> list[str]:
    lines = ["| 算法 | Top-1 | Top-5 | MRR |", "|---|---|---|---|"]
    if base:
        lines.append(f"| 平均照片 0.8＋最像照片 0.2（原本） | {base['Top-1']:.3f} | {base['Top-5']:.3f} | {base['MRR']:.3f} |")
    for s, w, st in cv["rows"]:
        lab = f"LDA（收縮 {s}）" + (f"＋英文描述 {w}" if w else "")
        lines.append(f"| {lab} | {st['Top-1']:.3f} | {st['Top-5']:.3f} | {st['MRR']:.3f} |")
    return lines
