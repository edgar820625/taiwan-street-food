"""比較不同大小的 OpenAI CLIP（網站照片辨識用）：ViT-B/32（目前）、ViT-B/16、ViT-L/14。

只做評估，不改網站資料。照片用網站目前實際使用的那一批（docs/data/photos.json，已排除非食物、放錯料理、離群照片），
每個模型都重新算照片向量與英文外觀描述（data/seed/dish_en.csv）的文字向量，再用 tsfe/photoclf.py 同樣的
5 份交叉驗證比較：
- 平均照片 0.8＋最像照片 0.2（原本的算法）
- 照片分類層（LDA＋英文描述，參數同樣由交叉驗證挑）
- 只看英文描述（零樣本，看模型本身認不認得這道菜）
另外記錄 CPU 上每張照片的編碼時間，以及瀏覽器版（Xenova ONNX，q8）要下載的檔案大小。
結果寫到 data/eval/clip_models.md。
"""
from __future__ import annotations

import json
import time

import numpy as np

from . import config, db, photoclf
from .embedding import load_dish_en

MODELS = [
    ("ViT-B/32（目前）", "openai/clip-vit-base-patch32", "Xenova/clip-vit-base-patch32"),
    ("ViT-B/16", "openai/clip-vit-base-patch16", "Xenova/clip-vit-base-patch16"),
    ("ViT-L/14", "openai/clip-vit-large-patch14", "Xenova/clip-vit-large-patch14"),
]


def _browser_size(repo: str) -> str:
    """瀏覽器版要下載的視覺模型大小（q8 量化的 onnx/vision_model_quantized.onnx）。查不到就回傳「？」。"""
    try:
        import requests
        r = requests.get(f"https://huggingface.co/api/models/{repo}/tree/main/onnx", timeout=30)
        files = {x["path"]: x.get("size", 0) for x in r.json()}
        for name in ("onnx/vision_model_quantized.onnx", "onnx/vision_model_int8.onnx"):
            if files.get(name):
                return f"{files[name] / 1048576:.0f} MB"
        return "沒有 q8 版"
    except Exception as ex:
        print("查不到瀏覽器版大小：", repo, ex)
        return "？"


def _encode(name: str, paths: list[str], texts: list[str]) -> tuple[np.ndarray, np.ndarray, float]:
    import torch
    from PIL import Image
    from transformers import CLIPModel, CLIPProcessor
    torch.set_num_threads(max(1, torch.get_num_threads()))
    model = CLIPModel.from_pretrained(name).eval()
    proc = CLIPProcessor.from_pretrained(name)
    out = []
    t0 = time.time()
    with torch.no_grad():
        for i in range(0, len(paths), 32):
            imgs = [Image.open(p).convert("RGB") for p in paths[i:i + 32]]
            out.append(model.get_image_features(**proc(images=imgs, return_tensors="pt")).numpy())
            if i % 640 == 0:
                print(f"  {name}：{i + len(imgs)}/{len(paths)} 張（{time.time() - t0:.0f}s）", flush=True)
        sec = (time.time() - t0) / max(len(paths), 1)
        T = model.get_text_features(**proc(text=texts, return_tensors="pt", padding=True, truncation=True)).numpy()
    l2 = lambda x: (x / np.clip(np.linalg.norm(x, axis=1, keepdims=True), 1e-9, None)).astype(np.float32)
    return l2(np.vstack(out)), l2(T), sec


def run() -> str:
    web = json.loads((config.ROOT / "docs" / "data" / "photos.json").read_text(encoding="utf-8"))
    want = {x["url"]: x["dish"] for x in web["items"]}
    dishes = {d["id"]: d for d in json.loads((config.ROOT / "docs" / "data" / "dishes.json").read_text(encoding="utf-8"))}
    with db.session() as con:
        rows = con.execute("SELECT url, path, dish_id FROM photo WHERE keep=1 AND url IS NOT NULL AND path IS NOT NULL ORDER BY id").fetchall()
    seen, paths, pd = set(), [], []
    for r in rows:
        if r["url"] in want and r["url"] not in seen and (config.ROOT / r["path"]).exists():
            seen.add(r["url"]); paths.append(str(config.ROOT / r["path"])); pd.append(r["dish_id"])
    print(f"網站照片 {len(want)} 張，找得到檔案的 {len(paths)} 張")
    cls = sorted(set(pd))
    ci = {c: i for i, c in enumerate(cls)}
    y = np.array([ci[d] for d in pd])
    query = np.array([dishes.get(d, {}).get("scope") == "台灣小吃" for d in pd])
    en = load_dish_en()
    texts = [config.PHOTO_CLF["prompt"].format(en=en.get(c, dishes.get(c, {}).get("name", c))) for c in cls]
    bawan = [i for i, d in enumerate(pd) if d in ("D114", "D115")]

    lines = ["# 照片辨識：不同大小的 OpenAI CLIP", "",
             f"照片：網站目前使用的 {len(paths)} 張（{len(cls)} 道料理）；查詢：其中的台灣小吃照片。"
             "5 份交叉驗證（每道料理的照片分 5 份，輪流拿 1 份當查詢、其他照片當資料庫／訓練）。"
             "英文描述：data/seed/dish_en.csv。編碼時間是 GitHub Actions 的 CPU。", "",
             "| 模型 | 原本算法 Top-1 | Top-5 | 分類層＋描述 Top-1 | Top-5 | MRR | 只看描述 Top-1 | Top-5 | 肉圓照片的肉圓描述名次（中位數） | 每張編碼秒數 | 瀏覽器模型大小 |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    detail = []
    for label, name, repo in MODELS:
        print("模型：", name, flush=True)
        try:
            P, T, sec = _encode(name, paths, texts)
        except Exception as ex:
            print("失敗：", name, ex)
            lines.append(f"| {label} | 失敗：{ex} |")
            continue
        base = photoclf.baseline_cv(P, y, len(cls), query)
        cv = photoclf.cross_validate(P, y, len(cls), query, T)
        b = cv["best"]
        zs = P[query] @ T.T
        own = zs[np.arange(len(zs)), y[query]]
        rk = (zs > own[:, None]).sum(1)
        zt1, zt5 = float(np.mean(rk == 0)), float(np.mean(rk < 5))
        br = [int((P[i] @ T.T > P[i] @ T[ci["D114"]]).sum()) + 1 for i in bawan] if "D114" in ci else []
        size = _browser_size(repo)
        lines.append(f"| {label} | {base['Top-1']:.3f} | {base['Top-5']:.3f} | {b['stats']['Top-1']:.3f} | {b['stats']['Top-5']:.3f} | "
                     f"{b['stats']['MRR']:.3f} | {zt1:.3f} | {zt5:.3f} | {int(np.median(br)) if br else '–'} | {sec:.3f} | {size} |")
        detail += ["", f"### {label}（{name}）", "", f"選用：收縮 {b['shrink']}、英文描述權重 {b['text_w']}；"
                   f"機率 ≥ {b['conf']} 時算有把握（{b['conf_share']:.1%} 的照片，其中猜對 {(b['conf_acc'] or 0):.1%}）。"
                   f"肉圓／清蒸肉圓照片的肉圓描述名次：{br}", "", *photoclf.report_lines(cv, base)]
        print(lines[-1], flush=True)
    report = "\n".join(lines + detail) + "\n"
    out = config.DATA / "eval" / "clip_models.md"
    out.write_text(report, encoding="utf-8")
    print(report)
    return report
