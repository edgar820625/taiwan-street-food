"""Gradio 介面（本機展示用）：搜尋、冰箱食材、外觀相似、評估四個分頁。"""
from __future__ import annotations

import gradio as gr

from . import config, db
from .search import Engine

_cache: dict[str, Engine] = {}


def eng(model: str) -> Engine:
    if model not in _cache:
        con = db.connect()
        db.init(con)
        _cache[model] = Engine(con, model)
    return _cache[model]


def _cards(results) -> str:
    rows = []
    for i, r in enumerate(results, 1):
        tags = " ".join(f"`{t}`" for v in (r.tags or {}).values() for t in v)
        why = "<br>".join("✓ " + w for w in r.why) + "".join("<br>⚠ " + w for w in r.warn)
        rows.append(f"**{i}. {r.name}**（{r.category}・{r.main_method or '—'}・{r.difficulty or '—'}）{tags}<br>{why}<br>"
                    f"<sub>分數 {r.score:.3f}＝文字 {r.parts['text']:.2f}／圖片 {r.parts['image']:.2f}／食材 {r.parts['ingredient']:.2f}／扣分 {r.parts['penalty']:.2f}</sub>")
    return "\n\n".join(rows) or "沒有結果"


def do_search(text, image, model):
    res = eng(model).search(text or "", image=image)
    conds = "　".join(("【硬】" if c["hard"] else "【軟】") + c["text"] for c in res.parsed.get("conds", []))
    return f"### {res.answer}\n\n解析出的條件：{conds or '（無）'}\n\n" + _cards(res.results)


def do_fridge(text, pantry, aromatics=True):
    r = eng(config.DEFAULT_MODEL).fridge(text, use_pantry=pantry, use_aromatics=aromatics)
    out = [f"已對應：{'、'.join(r['mapped']) or '—'}"]
    if r["unknown"]:
        out.append(f"無法辨識：{'、'.join(r['unknown'])}")
    out.append("### 可以直接做\n" + "\n".join(f"- **{x['name']}**　你有：{'、'.join(x['have'])}" for x in r["ready"][:12]))
    out.append("### 還差一點\n" + "\n".join(f"- **{x['name']}**　還缺：{'、'.join(x['missing'])}" for x in r["almost"][:12]))
    return "\n\n".join(out)


def do_visual(image, scope, model):
    if image is None:
        return "請上傳一張料理照片"
    r = eng(model).visual(image, scope=None if scope == "全部" else scope)
    head = f"### 這可能是：{r['guess']['name']}\n" + ("" if r["excluded_self"] else "（第 1、2 名分數接近，也可能是下面的料理）")
    return head + "\n" + "\n".join(f"- **{x['name']}**（{x['category']}）共有食材：{'、'.join(x['shared']) or '—'}" for x in r["results"])


def build_ui():
    with gr.Blocks(title="台灣小吃誌・多模態搜尋") as ui:
        gr.Markdown("# 台灣小吃誌　Taiwanese Street Food Explorer")
        with gr.Tab("搜尋"):
            with gr.Row():
                text = gr.Textbox(label="用文字描述，或直接問一句話", value="我想找一道適合兩個人吃、含有海鮮，而且製作時間不超過 30 分鐘的台灣料理。", lines=2, scale=3)
                img = gr.Image(label="上傳料理照片（選填）", type="pil", scale=1)
            model = gr.Radio(list(config.MODELS), value=config.DEFAULT_MODEL, label="模型（jina＝jina-clip-v2，clip＝OpenAI CLIP 對照）")
            out = gr.Markdown()
            gr.Button("搜尋", variant="primary").click(do_search, [text, img, model], out)
        with gr.Tab("冰箱食材"):
            have = gr.Textbox(label="手動輸入（以「、」分隔）", value="蚵仔、雞蛋、番薯粉、小白菜、麵粉、青蔥")
            pantry = gr.Checkbox(value=True, label="常備食材視為已有：調味料、水、食用油")
            aromatics = gr.Checkbox(value=True, label="辛香料也視為已有：蒜頭、薑、辣椒")
            out2 = gr.Markdown()
            gr.Button("推薦料理", variant="primary").click(do_fridge, [have, pantry, aromatics], out2)
        with gr.Tab("外觀相似"):
            img3 = gr.Image(label="料理照片", type="pil")
            scope = gr.Radio(["台灣小吃", "全部"], value="台灣小吃", label="範圍")
            model3 = gr.Radio(list(config.MODELS), value=config.DEFAULT_MODEL, label="模型")
            out3 = gr.Markdown()
            gr.Button("找相似料理", variant="primary").click(do_visual, [img3, scope, model3], out3)
        with gr.Tab("評估"):
            gr.Markdown("執行 `python -m tsfe evaluate` 會用 data/eval/queries.csv 比較兩個模型的 Precision@5、Recall@10 與 MRR，結果寫在 data/eval/report.md。")
    return ui
