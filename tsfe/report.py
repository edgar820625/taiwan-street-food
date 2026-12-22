"""資料管線報告：寫到 data/pipeline_report.md，方便檢查每次執行的結果。"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import config, db


def write() -> dict:
    con = db.connect()
    db.init(con)
    q = lambda sql, *a: con.execute(sql, a).fetchone()[0]
    total = q("SELECT count(*) FROM dish")
    with_r = q("SELECT count(DISTINCT dish_id) FROM recipe")
    recipes = q("SELECT count(*) FROM recipe")
    by_src = con.execute("SELECT source, count(*) c FROM recipe GROUP BY source").fetchall()
    ing_all = q("SELECT count(*) FROM recipe_ingredient")
    ing_ok = q("SELECT count(*) FROM recipe_ingredient WHERE name IS NOT NULL")
    grams_ok = q("SELECT count(*) FROM recipe_ingredient WHERE grams IS NOT NULL")
    # 沒寫用量的水、冰塊：熱量是 0，不需要克數，不列入換算的分母
    no_need = q("SELECT count(*) FROM recipe_ingredient WHERE grams IS NULL AND name IN ('水', '冰')")
    unmapped = con.execute("SELECT raw, count(*) c FROM recipe_ingredient WHERE name IS NULL GROUP BY raw ORDER BY c DESC LIMIT 80").fetchall()
    photos = q("SELECT count(*) FROM photo")
    kept = q("SELECT count(*) FROM photo WHERE keep=1")
    nut = con.execute("SELECT confidence, count(*) c FROM dish_nutrition GROUP BY confidence").fetchall()
    mapped = q("SELECT count(*) FROM nutri_map")
    est = q("SELECT count(*) FROM recipe WHERE minutes_estimated=1")
    emb = {}
    for m in config.MODELS:
        f = config.EMB_DIR / m / "ids.json"
        if f.exists():
            ids = json.loads(f.read_text(encoding="utf-8"))
            emb[m] = {"recipes": len(ids["recipe_id"]), "photos": len(ids["photo_id"])}
    pct = lambda a, b: f"{a / b:.0%}" if b else "—"
    lines = [
        "# 資料管線報告", "", f"產生時間：{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", "",
        "| 項目 | 數量 |", "|---|---|",
        f"| 有食譜的料理 | {with_r} / {total}（{pct(with_r, total)}） |",
        f"| 食譜 | {recipes}（" + "、".join(f"{r['source']} {r['c']}" for r in by_src) + "） |",
        f"| 食材行對到標準名 | {ing_ok} / {ing_all}（{pct(ing_ok, ing_all)}） |",
        f"| 食材行換算出克數 | {grams_ok} / {ing_all - no_need}（{pct(grams_ok, ing_all - no_need)}；沒寫用量的水、冰塊 {no_need} 行不列入） |",
        f"| 製作時間用估計值 | {est} / {recipes} |",
        f"| 照片（保留／全部） | {kept} / {photos} |",
        f"| 營養對照表已填 | {mapped} / 321 種食材 |",
        f"| 有營養值的料理 | " + ("、".join(f"{r['confidence']} {r['c']}" for r in nut) or "0") + " |",
        f"| 向量 | " + ("、".join(f"{k}：食譜 {v['recipes']}、照片 {v['photos']}" for k, v in emb.items()) or "未建立") + " |",
        "", "## 最常對不到的食材寫法", "", "、".join(f"{u['raw']}×{u['c']}" for u in unmapped) or "（無）",
    ]
    rep = config.DATA / "eval" / "report.md"
    if rep.exists():
        lines += ["", "## 檢索評估", "", rep.read_text(encoding="utf-8")]
    (config.DATA / "pipeline_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"dishes_with_recipes": with_r, "recipes": recipes, "photos_kept": kept}
