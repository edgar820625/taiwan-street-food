"""照片 → 料理的外觀分數（evaluate.py、search.py 共用；網站 docs/assets/app.js 的 T.imageScores 用同樣的算法）。

每道料理的分數 = mean × 和這道料理「平均照片」的相似度 + max × 和最像那張照片的相似度
              + recipe × 和最像那份食譜文字的相似度 + name × 和「○○的特寫照片」文字的相似度。
平均照片（所有照片向量相加再正規化）代表這道菜整體的樣子，比只看最像的一張穩定：
單張照片常因碗盤、背景、光線剛好相近而搶到第一名。
"""
from __future__ import annotations

import numpy as np

from . import config


def class_sums(P: np.ndarray, pcol: np.ndarray, n_cls: int) -> tuple[np.ndarray, np.ndarray]:
    S = np.zeros((n_cls, P.shape[1]), np.float32)
    np.add.at(S, pcol, P)
    return S, np.bincount(pcol, minlength=n_cls).astype(np.float32)


def scores(q: np.ndarray, P: np.ndarray, pcol: np.ndarray, n_cls: int, sums=None, RT=None, rcol=None, N=None,
           w: dict | None = None, exclude: int | None = None) -> np.ndarray:
    """回傳每個料理欄位的分數；沒有照片的料理是 -9。exclude：留一法評估時扣掉的那張照片。"""
    w = w or config.IMAGE_W
    S, cnt = sums if sums is not None else class_sums(P, pcol, n_cls)
    sp = P @ q
    if exclude is not None:
        S = S.copy(); cnt = cnt.copy()
        S[pcol[exclude]] -= P[exclude]; cnt[pcol[exclude]] -= 1
        sp[exclude] = -9
    has = cnt > 0
    m = S / np.clip(np.linalg.norm(S, axis=1, keepdims=True), 1e-9, None)
    out = w.get("mean", 0) * (m @ q)
    if w.get("max", 0):
        best = np.full(n_cls, -9.0, np.float32); np.maximum.at(best, pcol, sp)
        out = out + w["max"] * np.where(best > -9, best, 0)
    if w.get("recipe", 0) and RT is not None and len(RT):
        br = np.full(n_cls, -9.0, np.float32); np.maximum.at(br, rcol, RT @ q)
        out = out + w["recipe"] * np.where(br > -9, br, 0)
    if w.get("name", 0) and N is not None:
        out = out + w["name"] * (N @ q)
    return np.where(has, out, -9.0)
