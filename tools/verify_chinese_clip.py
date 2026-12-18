"""換模型前的驗證：量化後的 Chinese-CLIP 照片模型在網站照片上掉多少準確率，並把為 ViT-B/32 調的門檻換算過來。

情境和網站一樣：資料庫與分類層用管線的 float32 向量，查詢用瀏覽器的 q8 向量。
可以給好幾個匯出資料夾（不同量化方式），會挑最準的一個；和 float32 相比 Top-1 掉超過 --max-drop 就失敗。

  python tools/verify_chinese_clip.py dist/a dist/b --best-file dist/best.txt
輸出 data/eval/chinese_clip_web.md。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tsfe import config, db, photoclf  # noqa: E402

MODEL = "OFA-Sys/chinese-clip-vit-base-patch16"
l2 = lambda x: (x / np.clip(np.linalg.norm(x, axis=1, keepdims=True), 1e-9, None)).astype(np.float32)


def load_photos():
    """網站目前用的照片（docs/data/photos.json）裡，快取找得到檔案的。回傳 (路徑, 料理編號)。"""
    web = json.loads((config.ROOT / "docs/data/photos.json").read_text(encoding="utf-8"))
    want = {x["url"] for x in web["items"]}
    with db.session() as con:
        rows = con.execute("SELECT url, path, dish_id FROM photo WHERE keep=1 AND url IS NOT NULL AND path IS NOT NULL ORDER BY id").fetchall()
    seen, out = set(), []
    for r in rows:
        if r["url"] in want and r["url"] not in seen and (config.ROOT / r["path"]).exists():
            seen.add(r["url"]); out.append((r["path"], r["dish_id"]))
    print(f"網站照片 {len(want)} 張，找得到檔案的 {len(out)} 張", flush=True)
    return out


def encode(paths: list[str], onnx_dirs: list[Path], texts: dict[str, list[str]]):
    """同一批前處理過的照片，分別用 float32（PyTorch）與各個 q8 ONNX 編碼。"""
    import onnxruntime as ort
    import torch
    from PIL import Image
    from transformers import ChineseCLIPModel, ChineseCLIPProcessor
    m, proc = ChineseCLIPModel.from_pretrained(MODEL).eval(), ChineseCLIPProcessor.from_pretrained(MODEL)
    sess = {str(d): ort.InferenceSession(str(d / "onnx/vision_model_quantized.onnx"), providers=["CPUExecutionProvider"]) for d in onnx_dirs}
    out = {"fp32": [], **{k: [] for k in sess}}
    t0 = time.time()
    with torch.no_grad():
        T = {}
        for k, tx in texts.items():
            v = []
            for i in range(0, len(tx), 64):
                t = proc(text=tx[i:i + 64], return_tensors="pt", padding=True, truncation=True)
                v.append(m.text_projection(m.text_model(**t)[0][:, 0, :]).numpy())
            T[k] = l2(np.vstack(v))
        for i in range(0, len(paths), 16):
            px = proc(images=[Image.open(config.ROOT / p).convert("RGB") for p in paths[i:i + 16]], return_tensors="pt")["pixel_values"]
            out["fp32"].append(m.get_image_features(pixel_values=px).numpy())
            for k, s in sess.items():   # 一次一張：動態量化的縮放依整批輸入決定，瀏覽器每次只算一張
                out[k].append(np.vstack([s.run(None, {"pixel_values": px[j:j + 1].numpy()})[0] for j in range(len(px))]))
            if i % 320 == 0:
                print(f"  {i}/{len(paths)}（{time.time() - t0:.0f}s）", flush=True)
    return {k: l2(np.vstack(v)) for k, v in out.items()}, T


def mixed_cv(P, Q, y, n, query, T, b) -> dict:
    """用 P 訓練、用 Q 當查詢，參數固定為 b；分組和 photoclf.cross_validate 相同。"""
    f = photoclf.folds(y, b["folds"])
    q = np.where((f >= 0) & query)[0]
    Z = np.zeros((len(q), n), np.float32)
    for j in range(b["folds"]):
        sel = f[q] == j
        Z[sel] = photoclf.lda_logits(Q[q[sel]], photoclf.fit(P[f != j], y[f != j], n, b["shrink"]))
    Z = np.where(np.isfinite(Z), b["a"] * Z + b["c"] * 100 * (Q[q] @ T.T), -1e9)
    return photoclf._rank_stats(Z, y[q])


def geometry(P, y, n) -> dict:
    """export_web.py 用到的幾個量：離群（和同料理其他照片的相似度、比中位數低多少）、放錯料理的差距、外觀分數的分散程度。"""
    S = np.zeros((n, P.shape[1]), np.float32); np.add.at(S, y, P)
    cnt = np.bincount(y, minlength=n)
    M = l2(S); sim = np.full(len(P), np.nan); gap = np.full(len(P), np.nan); spread = []
    for i, c in enumerate(y):
        if cnt[c] < 2:
            continue
        s = M @ P[i]; mine = S[c] - P[i]
        s[c] = sim[i] = mine @ P[i] / np.linalg.norm(mine)
        spread.append(s.std()); gap[i] = np.delete(s, c).max() - s[c]
    low = np.full(len(P), np.nan)
    for c in range(n):
        r = np.where(y == c)[0]
        if len(r) >= 3:
            low[r] = np.median(sim[r]) - sim[r]
    return {"sim": sim, "low": low, "gap": gap, "spread": float(np.mean(spread))}


def p_nonfood(P, C) -> np.ndarray:
    z = 100 * P @ C.T
    return photoclf.softmax(z)[:, ~np.array([f for _, f in config.PHOTO_CONCEPTS])].sum(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--best-file", type=Path, required=True)
    ap.add_argument("--max-drop", type=float, default=0.015)
    a = ap.parse_args()
    ph = load_photos()
    dishes = {d["id"]: d for d in json.loads((config.ROOT / "docs/data/dishes.json").read_text(encoding="utf-8"))}
    cls = sorted({d for _, d in ph}); ci = {c: i for i, c in enumerate(cls)}
    y = np.array([ci[d] for _, d in ph]); n = len(cls)
    query = np.array([dishes.get(d, {}).get("scope") == "台灣小吃" for _, d in ph])
    V, TT = encode([p for p, _ in ph], a.dirs, {"dish": [f"一張{dishes.get(c, {}).get('name', c)}的照片" for c in cls],
                                                "concept": [c for c, _ in config.PHOTO_CONCEPTS_ZH]})
    P, T = V["fp32"], TT["dish"]
    b = photoclf.cross_validate(P, y, n, query, T)["best"]
    ref = b["stats"]
    L = ["# Chinese-CLIP ViT-B/16 上線前驗證", "",
         f"網站照片 {len(ph)} 張、{n} 道料理；查詢是其中的台灣小吃照片（{b['n_queries']} 張），5 份交叉驗證。"
         "資料庫與分類層用 float32 向量，查詢用瀏覽器的 q8 模型（和網站實際情況相同）。", "",
         "| 查詢模型 | 照片模型大小 | Top-1 | Top-5 | MRR | 和 float32 向量的 cosine（中位數／最低） |", "|---|---|---|---|---|---|",
         f"| float32 | – | {ref['Top-1']:.3f} | {ref['Top-5']:.3f} | {ref['MRR']:.3f} | 1 |"]
    best = None
    for d in a.dirs:
        Q = V[str(d)]; st = mixed_cv(P, Q, y, n, query, T, b); cos = (P * Q).sum(1)
        mb = (d / "onnx/vision_model_quantized.onnx").stat().st_size / 1048576
        L.append(f"| q8（{d.name}） | {mb:.0f} MB | {st['Top-1']:.3f} | {st['Top-5']:.3f} | {st['MRR']:.3f} | {np.median(cos):.3f}／{cos.min():.3f} |")
        if best is None or st["MRR"] > best[1]["MRR"]:
            best = (d, st)
    # 門檻換算：讓新模型超過門檻的照片比例和 ViT-B/32 一樣
    old = config.EMB_DIR / "clip"
    if (old / "photo.npy").exists():
        ids = json.loads((old / "ids.json").read_text(encoding="utf-8"))
        pos = {k: i for i, k in enumerate(ids["photo_key"])}
        rows = [i for i, (p, _) in enumerate(ph) if p in pos]
        O = l2(np.load(old / "photo.npy")[[pos[ph[i][0]] for i in rows]])
        yy = y[rows]; go, gn = geometry(O, yy, n), geometry(P[rows], yy, n)
        L += ["", f"## 門檻換算（{len(rows)} 張照片，讓超過門檻的比例和 ViT-B/32 相同）", "",
              "| 設定 | ViT-B/32 | 超過的比例 | Chinese-CLIP |", "|---|---|---|---|"]
        for name, key, th, lower in (("PHOTO_OUTLIER_SIM", "sim", config.PHOTO_OUTLIER_SIM, True),
                                     ("PHOTO_OUTLIER_MARGIN", "low", config.PHOTO_OUTLIER_MARGIN, False),
                                     ("PHOTO_MISLABEL_GAP", "gap", config.PHOTO_MISLABEL_GAP, False)):
            o, w = go[key][np.isfinite(go[key])], gn[key][np.isfinite(gn[key])]
            share = float((o < th).mean() if lower else (o > th).mean())
            L.append(f"| {name} | {th} | {share:.2%} | {np.quantile(w, share if lower else 1 - share):.3f} |")
        L.append(f"| 外觀分數的分散程度（標準差） | {go['spread']:.4f} | – | {gn['spread']:.4f}（{gn['spread'] / go['spread']:.2f} 倍） |")
        if (old / "concepts.npy").exists():
            po, pn = p_nonfood(O, l2(np.load(old / "concepts.npy"))), p_nonfood(P[rows], TT["concept"])
            t = config.NONFOOD_PROB
            L.append(f"| NONFOOD_PROB（已篩過的網站照片，應該都是食物） | {t} | {(po > t).mean():.2%} | 同樣 {t} 時為 {(pn > t).mean():.2%} |")
    ok = best[1]["Top-1"] >= ref["Top-1"] - a.max_drop
    L += ["", f"採用：{best[0].name}（Top-1 {best[1]['Top-1']:.3f}，float32 {ref['Top-1']:.3f}，容許下降 {a.max_drop}）→ {'通過' if ok else '未通過'}", ""]
    (config.DATA / "eval/chinese_clip_web.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
    a.best_file.write_text(str(best[0]))
    if not ok:
        raise SystemExit("量化後準確率掉太多，不採用")


if __name__ == "__main__":
    main()
