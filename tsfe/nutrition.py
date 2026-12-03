"""營養計算：TFDA 為主、USDA FoodData Central 為輔。

資料檔（自行下載，放在 data/nutrition/）：
- TFDA 食品營養成分資料庫（政府資料開放平臺），長表格式：整合編碼、樣品名稱、分析項、每100克含量
- USDA FDC 的 Foundation Foods 與 SR Legacy CSV：food.csv、food_nutrient.csv
- mapping.csv：ingredient,source,ref   （source 為 tfda 或 usda；ref 為整合編碼或 fdc_id）

計算方式：
1. 每份食譜：各食材克數 × 每 100 g 營養 / 100，加總後除以份數。
2. 炸物另加吸油：主要做法為炸時，加上 (食材總重 × OIL_ABSORPTION) 的油。
3. 骨頭、整株香草等不可食部分只計 INEDIBLE_FACTOR。
4. 覆蓋率 = 有營養資料的食材重量 / 可換算食材總重；<0.6 的食譜不採用。
5. 料理值 = 採用食譜的中位數；可信度依中位覆蓋率：≥0.8 可信、0.6–0.8 參考。
"""
from __future__ import annotations

import csv
import sqlite3
import statistics
from pathlib import Path

from . import config

TFDA_ITEMS = {"修正熱量": "kcal", "熱量": "kcal", "粗蛋白": "protein", "粗脂肪": "fat", "總碳水化合物": "carb"}
USDA_IDS = {"1008": "kcal", "2047": "kcal", "1003": "protein", "1004": "fat", "1005": "carb"}
INEDIBLE_WORDS = ("骨", "八角", "月桂葉", "香茅", "甘草", "當歸", "竹筒")
ZERO_KCAL = {"水"}
OIL_PER_100G = {"kcal": 884, "protein": 0, "fat": 100, "carb": 0}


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
            if key == "kcal" and item == "熱量" and "kcal" in d:
                continue  # 優先用修正熱量
            d[key] = _f(r.get("每100克含量") or r.get("每單位含量"))
    con.executemany("INSERT OR REPLACE INTO nutri_tfda VALUES (?,?,?,?,?,?)",
                    [(c, d["name"], d.get("kcal"), d.get("protein"), d.get("fat"), d.get("carb")) for c, d in rows.items()])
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
    con.executemany("INSERT OR REPLACE INTO nutri_usda VALUES (?,?,?,?,?,?)",
                    [(i, d["name"], d.get("kcal"), d.get("protein"), d.get("fat"), d.get("carb")) for i, d in keep.items()])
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
        r = con.execute(f"SELECT kcal,protein,fat,carb FROM {table} WHERE {key}=?", (m["ref"],)).fetchone()
        if r and r["kcal"] is not None:
            out[m["ingredient"]] = dict(r)
    return out


def recipe_nutrition(items: list[tuple[str | None, float | None]], servings: float | None,
                     fried: bool, table: dict[str, dict]) -> dict | None:
    """items: [(標準食材, 克數)]；回傳每人份營養與覆蓋率。"""
    total_w = covered_w = 0.0
    acc = {"kcal": 0.0, "protein": 0.0, "fat": 0.0, "carb": 0.0}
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
                acc[k] += g * (table[name][k] or 0) / 100
    if total_w == 0:
        return None
    if fried:
        oil = total_w * config.OIL_ABSORPTION
        for k in acc:
            acc[k] += oil * OIL_PER_100G[k] / 100
    s = servings or 1
    out = {k: round(v / s, 1) for k, v in acc.items()}
    out["coverage"] = round(covered_w / total_w, 3)
    return out


def dish_summary(recipe_rows: list[dict]) -> dict | None:
    ok = [r for r in recipe_rows if r and r["coverage"] >= config.CONF_REFERENCE]
    if not ok:
        return None
    med = {k: round(statistics.median(r[k] for r in ok), 1) for k in ("kcal", "protein", "fat", "carb")}
    cov = statistics.median(r["coverage"] for r in ok)
    med["confidence"] = "可信" if cov >= config.CONF_RELIABLE else "參考"
    med["n_recipes"] = len(ok)
    return med
