"""營養計算：TFDA 為主、USDA FoodData Central 為輔。

資料檔（自行下載，放在 data/nutrition/）：
- TFDA 食品營養成分資料庫（政府資料開放平臺），長表格式：整合編碼、樣品名稱、分析項、每100克含量
- USDA FDC 的 Foundation Foods 與 SR Legacy CSV：food.csv、food_nutrient.csv
- mapping.csv：ingredient,source,ref   （source 為 tfda 或 usda；ref 為整合編碼或 fdc_id）

計算方式：
1. 每份食譜：各食材克數 × 每 100 g 營養 / 100，加總後除以份數。
2. 炸物另加吸油：主要做法為炸時，加上 (食材總重 × OIL_ABSORPTION) 的油；
   食譜裡 ≥ FRY_OIL_MIN_G 克的油是炸油，不整鍋計入（吃下去的只有吸油的部分）。
3. 骨頭、整株香草等不可食部分只計 INEDIBLE_FACTOR。
4. 覆蓋率 = 重量覆蓋（有營養資料的重量 / 可換算克數的總重）
          × 份量覆蓋（主要材料裡換算得出克數的比例；「適量」的調味料不算）
   兩者相乘，避免「芋頭 1/2 顆」「米粉 適量」這種主角沒有克數時，被誤判為可信。<0.6 的食譜不採用。
5. 料理值 = 熱量居中的那一份食譜的整組數值（熱量、蛋白質、脂肪、碳水、纖維、鈉來自同一份食譜，彼此一致）；
   可信度依那份食譜的覆蓋率：≥0.8 可信、0.6–0.8 參考。
6. 作者寫的份數算出每人份超過 MAX_KCAL_PER_SERVING 時，份數明顯對不上（例：一鍋滷肉寫 1 人份），改依總重重估。
膳食纖維（g）與鈉（mg）只在對照表有資料的食材才計入，查不到的食材當 0，所以是偏低的估計。
"""
from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from . import config

TFDA_ITEMS = {"修正熱量": "kcal", "熱量": "kcal", "粗蛋白": "protein", "粗脂肪": "fat", "總碳水化合物": "carb",
              "膳食纖維": "fiber", "總膳食纖維": "fiber", "鈉": "sodium"}
USDA_IDS = {"1008": "kcal", "2047": "kcal", "1003": "protein", "1004": "fat", "1005": "carb", "1079": "fiber", "1093": "sodium"}
NUTRIENTS = ("kcal", "protein", "fat", "carb", "fiber", "sodium")   # 鈉的單位是 mg，其餘是 kcal 或 g
INEDIBLE_WORDS = ("骨", "八角", "月桂葉", "香茅", "甘草", "當歸", "竹筒")
ZERO_KCAL = {"水"}
OIL_PER_100G = {"kcal": 884, "protein": 0, "fat": 100, "carb": 0, "fiber": 0, "sodium": 0}
FRY_OILS = {"食用油", "沙拉油", "豬油", "橄欖油", "麻油"}   # 炸物食譜裡大量的這些油是炸油


def _f(x) -> float | None:
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None


def load_tfda(con: sqlite3.Connection, path: Path) -> int:
    rows: dict[str, dict] = {}
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            item = (r.get("分析項") or "").strip()
            key = TFDA_ITEMS.get(item)
            if not key:
                continue
            code = r.get("整合編號") or r.get("整合編碼") or r.get("樣品名稱")
            d = rows.setdefault(code, {"name": r.get("樣品名稱", "")})
            if key in d and (item == "熱量" or (key == "fiber" and item == "膳食纖維")):
                continue  # 優先用修正熱量、總膳食纖維
            d[key] = _f(r.get("每100克含量") or r.get("每單位含量"))
    con.executemany("INSERT OR REPLACE INTO nutri_tfda(code,name,kcal,protein,fat,carb,fiber,sodium) VALUES (?,?,?,?,?,?,?,?)",
                    [(c, d["name"], *(d.get(k) for k in NUTRIENTS)) for c, d in rows.items()])
    return len(rows)


def load_usda(con: sqlite3.Connection, folder: Path) -> int:
    keep = {}
    with open(folder / "food.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("data_type") in ("foundation_food", "sr_legacy_food"):
                keep[r["fdc_id"]] = {"name": r["description"]}
    with open(folder / "food_nutrient.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            d = keep.get(r["fdc_id"])
            key = USDA_IDS.get(r["nutrient_id"])
            if d is not None and key and key not in d:
                d[key] = _f(r["amount"])
    con.executemany("INSERT OR REPLACE INTO nutri_usda(fdc_id,name,kcal,protein,fat,carb,fiber,sodium) VALUES (?,?,?,?,?,?,?,?)",
                    [(i, d["name"], *(d.get(k) for k in NUTRIENTS)) for i, d in keep.items()])
    return len(keep)


def load_mapping(con: sqlite3.Connection, path: Path) -> int:
    with open(path, encoding="utf-8-sig") as f:
        rows = [(r["ingredient"], r["source"], r["ref"]) for r in csv.DictReader(f) if r.get("ref")]
    con.executemany("INSERT OR REPLACE INTO nutri_map VALUES (?,?,?)", rows)
    return len(rows)


def per100g(con: sqlite3.Connection) -> dict[str, dict]:
    out = {}
    for m in con.execute("SELECT * FROM nutri_map"):
        table, key = ("nutri_tfda", "code") if m["source"] == "tfda" else ("nutri_usda", "fdc_id")
        r = con.execute(f"SELECT kcal,protein,fat,carb,fiber,sodium FROM {table} WHERE {key}=?", (m["ref"],)).fetchone()
        if r and r["kcal"] is not None:
            out[m["ingredient"]] = dict(r)
    return out


def estimate_servings(items: list[tuple[str | None, float | None]]) -> int:
    """食譜沒寫份數時，依可食總重估：每人份約 SERVING_G 克（至少 1 人份）。"""
    total = sum(g for n, g in items if g and n not in ZERO_KCAL)
    return max(1, round(total / config.SERVING_G)) if total else 1


def recipe_nutrition(items: list[tuple[str | None, float | None]], servings: float | None,
                     fried: bool, table: dict[str, dict], minor: set[str] | None = None) -> dict | None:
    """items: [(標準食材, 克數)]；minor 是調味料等「沒有克數也沒關係」的食材。回傳每人份營養與覆蓋率。"""
    minor = minor or set()
    if fried:   # 炸油：整鍋油不會全吃下去，交給下面的吸油率估計
        items = [(n, g) for n, g in items if not (n in FRY_OILS and g and g >= config.FRY_OIL_MIN_G)]
    main_lines = [(n, g) for n, g in items if n not in minor and n not in ZERO_KCAL]
    portion_cov = (sum(1 for _, g in main_lines if g) / len(main_lines)) if main_lines else 1.0
    total_w = covered_w = 0.0
    acc = {k: 0.0 for k in NUTRIENTS}
    for name, grams in items:
        if not grams:
            continue
        g = grams * (config.INEDIBLE_FACTOR if name and any(w in name for w in INEDIBLE_WORDS) else 1)
        total_w += g
        if name in ZERO_KCAL:
            covered_w += g
            continue
        if name in table:
            covered_w += g
            for k in acc:
                acc[k] += g * (table[name].get(k) or 0) / 100
    if total_w == 0:
        return None
    if fried:
        oil = total_w * config.OIL_ABSORPTION
        for k in acc:
            acc[k] += oil * OIL_PER_100G[k] / 100
    s = servings or estimate_servings(items)   # 沒寫份數：依總重估，不把整份當一人份
    if servings and acc["kcal"] / servings > config.MAX_KCAL_PER_SERVING:
        s = max(servings, estimate_servings(items))   # 份數明顯寫錯（一大鍋寫 1 人份）
    out = {k: round(v / s, 1) for k, v in acc.items()}
    out["coverage"] = round(covered_w / total_w * portion_cov, 3)
    return out


def dish_summary(recipe_rows: list[dict]) -> dict | None:
    ok = sorted((r for r in recipe_rows if r and r["coverage"] >= config.CONF_REFERENCE), key=lambda r: r["kcal"])
    if not ok:
        return None
    mid = ok[(len(ok) - 1) // 2]          # 熱量居中的那份食譜（偶數份取較低的那份）
    out = {k: mid.get(k) for k in NUTRIENTS}
    out["confidence"] = "可信" if mid["coverage"] >= config.CONF_RELIABLE else "參考"
    out["n_recipes"] = len(ok)
    return out
