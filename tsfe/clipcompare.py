"""比較網站照片辨識可用的 CLIP 模型：OpenAI CLIP ViT-B/32（目前）、ViT-B/16、ViT-L/14，
以及 Chinese-CLIP（OFA-Sys）ViT-B/16、ViT-L/14。

只做評估，不改網站資料。照片用網站目前實際使用的那一批（docs/data/photos.json，已排除非食物、放錯料理、離群照片），
每個模型都重新算照片向量與英文外觀描述（data/seed/dish_en.csv）的文字向量，再用 tsfe/photoclf.py 同樣的
5 份交叉驗證比較：
- 平均照片 0.8＋最像照片 0.2（原本的算法）
- 照片分類層（LDA＋英文描述，參數同樣由交叉驗證挑）
- 只看英文描述（零樣本，看模型本身認不認得這道菜）
另外記錄 CPU 上每張照片的編碼時間，以及瀏覽器版（Xenova ONNX，q8）要下載的檔案大小。
結果寫到 data/eval/clip_models.md。

Chinese-CLIP 的文字端用中文（「一張{料理名}的照片」），OpenAI CLIP 用英文描述（data/seed/dish_en.csv）。
「用中文料理名找照片」：每道台灣小吃用中文名當查詢，在全部照片裡排名，看那道菜的照片排得多前面
（MAP、第 1 張是不是那道菜、前 5 張有沒有）。目前網站沒有文字模型，這項看的是能不能直接在瀏覽器用中文找照片；
OpenAI CLIP 另列「英文描述」那欄，代表先翻成英文再查的上限。

  python -m tsfe clip-compare                       # 全部模型
  python -m tsfe clip-compare --models b32,zh-b16   # 只跑指定的（代號見 MODELS）
"""
from __future__ import annotations

import json
import time

import numpy as np

from . import config, db, photoclf
from .embedding import load_dish_en

# (代號, 表格名稱, Hugging Face 模型, 瀏覽器版 ONNX, 種類)
MODELS = [
    ("b32", "OpenAI ViT-B/32（目前）", "openai/clip-vit-base-patch32", "Xenova/clip-vit-base-patch32", "openai"),
    ("b16", "OpenAI ViT-B/16", "openai/clip-vit-base-patch16", "Xenova/clip-vit-base-patch16", "openai"),
    ("l14", "OpenAI ViT-L/14", "openai/clip-vit-large-patch14", "Xenova/clip-vit-large-patch14", "openai"),
    ("zh-b16", "Chinese-CLIP ViT-B/16", "OFA-Sys/chinese-clip-vit-base-patch16", "Xenova/chinese-clip-vit-base-patch16", "chinese"),
    ("zh-l14", "Chinese-CLIP ViT-L/14", "OFA-Sys/chinese-clip-vit-large-patch14", "Xenova/chinese-clip-vit-large-patch14", "chinese"),
]
ZH_PROMPT = "一張{name}的照片"


def _browser_size(repo: str, part: str = "vision") -> str:
    """瀏覽器版要下載的模型大小（q8 量化的 onnx/{part}_model_quantized.onnx）。查不到就回傳「？」。"""
    try:
        import requests
        r = requests.get(f"https://huggingface.co/api/models/{repo}/tree/main/onnx", timeout=30)
        if r.status_code != 200:
            return "沒有瀏覽器版"
        files = {x["path"]: x.get("size", 0) for x in r.json()}
        for name in (f"onnx/{part}_model_quantized.onnx", f"onnx/{part}_model_int8.onnx"):
            if files.get(name):
                return f"{files[name] / 1048576:.0f} MB"
        return "沒有 q8 版"
    except Exception as ex:
        print("查不到瀏覽器版大小：", repo, ex)
        return "？"


def _text_to_photo(P: np.ndarray, Tq: np.ndarray, y: np.ndarray, classes: list[int]) -> dict:
    """每個類別用一條文字查詢，在全部照片裡排名。回傳 MAP、第 1 張命中率、前 5 張命中率。"""
    aps, h1, h5 = [], [], []
    for c in classes:
        order = np.argsort(-(P @ Tq[c]))
        rel = (y[order] == c)
        if not rel.any():
            continue
        hits = np.cumsum(rel)
        aps.append(float((hits[rel] / (np.flatnonzero(rel) + 1)).mean()))
        h1.append(bool(rel[0])); h5.append(bool(rel[:5].any()))
    return {"MAP": float(np.mean(aps)), "Hit@1": float(np.mean(h1)), "Hit@5": float(np.mean(h5)), "n": len(aps)}


def _encode(name: str, paths: list[str], text_sets: dict[str, list[str]], kind: str = "openai") -> tuple[np.ndarray, dict, float]:
    """回傳 (照片向量, {文字組名: 文字向量}, 每張照片編碼秒數)。"""
    import torch
    from PIL import Image
    if kind == "chinese":
        from transformers import ChineseCLIPModel as Model, ChineseCLIPProcessor as Processor
    else:
        from transformers import CLIPModel as Model, CLIPProcessor as Processor
    torch.set_num_threads(max(1, torch.get_num_threads()))
    model = Model.from_pretrained(name).eval()
    proc = Processor.from_pretrained(name)
    def text_feats(batch):
        t = proc(text=batch, return_tensors="pt", padding=True, truncation=True)
        if kind == "chinese":
            # transformers 4.x 的 ChineseCLIPModel.get_text_features 用 pooler_output，但文字模型建立時沒有 pooler（是 None），
            # 會出現「linear(): argument 'input' must be Tensor, not NoneType」。照 forward() 的做法取 [CLS] 再投影。
            h = model.text_model(input_ids=t["input_ids"], attention_mask=t["attention_mask"],
                                 token_type_ids=t.get("token_type_ids"))[0]
            return model.text_projection(h[:, 0, :]).numpy()
        return model.get_text_features(**t).numpy()

    with torch.no_grad():
        # 先算文字向量：文字端有錯就馬上失敗，不用等照片全部編完
        T = {key: np.vstack([text_feats(texts[i:i + 64]) for i in range(0, len(texts), 64)]) for key, texts in text_sets.items()}
        out = []
        t0 = time.time()
        for i in range(0, len(paths), 32):
            imgs = [Image.open(p).convert("RGB") for p in paths[i:i + 32]]
            out.append(model.get_image_features(**proc(images=imgs, return_tensors="pt")).numpy())
            if i % 640 == 0:
                print(f"  {name}：{i + len(imgs)}/{len(paths)} 張（{time.time() - t0:.0f}s）", flush=True)
        sec = (time.time() - t0) / max(len(paths), 1)
    l2 = lambda x: (x / np.clip(np.linalg.norm(x, axis=1, keepdims=True), 1e-9, None)).astype(np.float32)
    return l2(np.vstack(out)), {k: l2(v) for k, v in T.items()}, sec


def run(only: list[str] | None = None) -> str:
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
    text_en = [config.PHOTO_CLF["prompt"].format(en=en.get(c, dishes.get(c, {}).get("name", c))) for c in cls]
    text_zh = [ZH_PROMPT.format(name=dishes.get(c, {}).get("name", c)) for c in cls]
    bawan = [i for i, d in enumerate(pd) if d in ("D114", "D115")]
    snack_cls = sorted({int(i) for i in y[query]})   # 用中文名找照片：只查台灣小吃

    lines = ["# 照片辨識：OpenAI CLIP 與 Chinese-CLIP", "",
             f"照片：網站目前使用的 {len(paths)} 張（{len(cls)} 道料理）；查詢：其中的台灣小吃照片。"
             "5 份交叉驗證（每道料理的照片分 5 份，輪流拿 1 份當查詢、其他照片當資料庫／訓練）。"
             "描述文字：OpenAI CLIP 用英文描述（data/seed/dish_en.csv），Chinese-CLIP 用「一張{料理名}的照片」。"
             "編碼時間是 GitHub Actions 的 CPU。", "",
             "| 模型 | 原本算法 Top-1 | Top-5 | 分類層＋描述 Top-1 | Top-5 | MRR | 只看描述 Top-1 | Top-5 | 肉圓照片的肉圓描述名次（中位數） | 每張編碼秒數 | 瀏覽器模型大小 |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    t2p = ["", f"## 用中文料理名找照片（{len(snack_cls)} 道台灣小吃，每道用料理名查詢、在全部照片裡排名）", "",
           "目前網站沒有文字模型；這張表看能不能直接在瀏覽器用中文找照片。"
           "OpenAI CLIP 的「英文描述」是先翻成英文再查的參考值（網站要另外載入翻譯模型才做得到）。", "",
           "| 模型 | 查詢文字 | MAP | 第 1 張是那道菜 | 前 5 張有那道菜 | 瀏覽器文字模型大小 |", "|---|---|---|---|---|---|"]
    # 每個模型的結果存在 clip_models.json：只跑部分模型時，其他模型沿用上次的結果
    store_p = config.DATA / "eval" / "clip_models.json"
    store = json.loads(store_p.read_text(encoding="utf-8")) if store_p.exists() else {}
    for key, label, name, repo, kind in MODELS:
        if only and key not in only:
            continue
        print("模型：", name, flush=True)
        res = {"row": "", "t2p": [], "detail": []}
        store[key] = res
        try:
            P, TT, sec = _encode(name, paths, {"en": text_en, "zh": text_zh}, kind)
        except Exception as ex:
            print("失敗：", name, ex)
            res["row"] = f"| {label} | 失敗：{str(ex)[:200]} |"
            continue
        T = TT["zh"] if kind == "chinese" else TT["en"]
        tsize = _browser_size(repo, "text")
        for tk, tlabel in (("zh", "中文料理名"), ("en", "英文描述")):
            if kind == "chinese" and tk == "en":
                continue
            r = _text_to_photo(P, TT[tk], y, snack_cls)
            res["t2p"].append(f"| {label} | {tlabel} | {r['MAP']:.3f} | {r['Hit@1']:.3f} | {r['Hit@5']:.3f} | {tsize} |")
        base = photoclf.baseline_cv(P, y, len(cls), query)
        cv = photoclf.cross_validate(P, y, len(cls), query, T)
        b = cv["best"]
        zs = P[query] @ T.T
        own = zs[np.arange(len(zs)), y[query]]
        rk = (zs > own[:, None]).sum(1)
        zt1, zt5 = float(np.mean(rk == 0)), float(np.mean(rk < 5))
        br = [int((P[i] @ T.T > P[i] @ T[ci["D114"]]).sum()) + 1 for i in bawan] if "D114" in ci else []
        size = _browser_size(repo)
        res["row"] = (f"| {label} | {base['Top-1']:.3f} | {base['Top-5']:.3f} | {b['stats']['Top-1']:.3f} | {b['stats']['Top-5']:.3f} | "
                     f"{b['stats']['MRR']:.3f} | {zt1:.3f} | {zt5:.3f} | {int(np.median(br)) if br else '–'} | {sec:.3f} | {size} |")
        res["detail"] = ["", f"### {label}（{name}）", "", f"選用：收縮 {b['shrink']}、英文描述權重 {b['text_w']}；"
                   f"機率 ≥ {b['conf']} 時算有把握（{b['conf_share']:.1%} 的照片，其中猜對 {(b['conf_acc'] or 0):.1%}）。"
                   f"肉圓／清蒸肉圓照片的肉圓描述名次：{br}", "", *photoclf.report_lines(cv, base)]
        print(res["row"], flush=True)
    store_p.parent.mkdir(parents=True, exist_ok=True)
    store_p.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    detail = []
    for key, *_ in MODELS:
        if key in store:
            lines.append(store[key]["row"]); t2p += store[key]["t2p"]; detail += store[key]["detail"]
    report = "\n".join(lines + t2p + detail) + "\n"
    out = config.DATA / "eval" / "clip_models.md"
    out.write_text(report, encoding="utf-8")
    print(report)
    return report
