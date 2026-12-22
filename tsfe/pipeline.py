"""離線資料管線，共 12 步。每一步都可以單獨重跑：

  1 load_seed          小吃清單、食材同義詞表 → dish / ingredient
  2 load_sources       讀取 TFDA / USDA 原始檔與營養對照表
  3 map_ingredients    檢查種子食材都能對到標準名
  4 crawl              依料理名稱到食譜網站抓食譜（JSON-LD）
  5 parse_recipes      原始食譜 → recipe / recipe_ingredient / recipe_step / recipe_method
  6 images             下載食譜照片（放在解析之後，照片才能連到食譜）
  7 normalize          食材對標準名、份量換克數、補估製作時間
  8 filter_images      去掉過小、過扁、重複的照片
  9 nutrition.compute  每份食譜與每道料理的營養
 10 dish_stats         核心食材（≥50% 食譜出現）、主要做法、時間與份數中位數、難易度
 11 tag_dishes         規則式口感／風味標註（人工確認過的不覆蓋）
 12 embedding.build    建立 CLIP 向量
"""
from __future__ import annotations

import csv
import hashlib
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from . import analysis, config, nutrition
from .db import split
from .ingredients import is_section, nutrition_key, parse_line, split_line
from .lexicon import load


def load_seed(con, **_):
    with open(config.SEED_DIR / "dishes.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    con.executemany("""INSERT INTO dish(id,name,category,aliases,region,scope,seed_ingredients) VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET name=excluded.name, category=excluded.category, aliases=excluded.aliases,
                       region=excluded.region, scope=excluded.scope, seed_ingredients=excluded.seed_ingredients""",
                    [(r["id"], r["name"], r["category"], r["aliases"], r["region"], r["scope"], r["ingredients"]) for r in rows])
    with open(config.SEED_DIR / "ingredients.csv", encoding="utf-8") as f:
        ing = list(csv.DictReader(f))
    con.executemany("INSERT OR REPLACE INTO ingredient VALUES(?,?,?,?,?)",
                    [(r["name"], r["parent"], r["group"], r["synonyms"], r["note"]) for r in ing])
    return {"dishes": len(rows), "ingredients": len(ing)}


def load_sources(con, **_):
    d = config.NUTRI_DIR
    out = {}
    tfda = next(iter(sorted(d.glob("tfda*.csv"))), None)
    if tfda:
        out["tfda"] = nutrition.load_tfda(con, tfda)
    if (d / "usda" / "food.csv").exists():
        out["usda"] = nutrition.load_usda(con, d / "usda")
    if (d / "mapping.csv").exists():
        out["mapping"] = nutrition.load_mapping(con, d / "mapping.csv")
    if not out:
        print("data/nutrition/ 沒有營養資料檔，略過。下載方式見 README。")
    return out


def map_ingredients(con, **_):
    lx = load()
    missing = sorted({i for r in con.execute("SELECT seed_ingredients FROM dish") for i in split(r[0]) if lx.canon(i) is None})
    if missing:
        print("以下種子食材對不到同義詞表：", "、".join(missing))
    return {"unmapped": len(missing)}


def crawl(con, limit: int | None = None, only: str | None = None, refresh: int = 0, **_):
    """先爬還沒爬過的料理；refresh=N 時，再挑 N 道「最久沒更新」的料理重新搜尋，把新食譜併進來。
    每道料理最多保留 config.CRAWL_KEEP_PER_DISH 份（新的優先），食譜網址相同的不重複。"""
    import os
    import time as _t
    from .crawl import SOURCES, crawl_dish
    raw_dir = config.RAW_DIR / "recipes"
    raw_dir.mkdir(parents=True, exist_ok=True)
    q = "SELECT id, name, aliases, category FROM dish" + (" WHERE id=?" if only else "") + " ORDER BY id"
    dishes = con.execute(q, (only,) if only else ()).fetchall()[: limit or None]
    minutes = os.environ.get("TSFE_CRAWL_MINUTES")
    deadline = _t.time() + float(minutes) * 60 if minutes else None
    n_src = max(1, sum(1 for s in SOURCES if s.enabled))
    per = max(1, config.CRAWL_MAX_RECIPES_PER_DISH // n_src)

    todo = [(d, False) for d in dishes if not (raw_dir / f"{d['id']}.json").exists()]
    # 已爬過、但沒有任何標題對得上的食譜（例：豬油拌飯先前只抓到麻油料理）→ 優先重新搜尋，
    # 搜不到的隔 CRAWL_RETRY_EMPTY_DAYS 天再試，不會每天重複。
    stale = _t.time() - config.CRAWL_RETRY_EMPTY_DAYS * 86400
    # 記錄每道料理上次用哪些名稱搜尋；名稱或別名改過（例：補上別名「翡翠炒帶子」）就馬上重搜
    searched_path = raw_dir / "_searched_names.json"
    searched = json.loads(searched_path.read_text(encoding="utf-8")) if searched_path.exists() else {}
    retry = []
    for d in dishes:
        p = raw_dir / f"{d['id']}.json"
        if not p.exists():
            continue
        old = json.loads(p.read_text(encoding="utf-8"))
        names = split(d["aliases"])
        if any(analysis.title_relevant(r["title"], d["name"], names, d["category"]) for r in old):
            continue
        # 檔案裡還留著舊的不相關食譜 → 從沒用新規則搜過，馬上重搜；
        # 已經是空的（新規則搜過但沒找到）→ 隔 CRAWL_RETRY_EMPTY_DAYS 天再試
        key = "、".join([d["name"], *names])
        if old or p.stat().st_mtime < stale or searched.get(d["id"]) != key:
            retry.append(d)
    if retry:
        print(f"沒有相關食譜、重新搜尋：{len(retry)} 道（" + "、".join(d["name"] for d in retry[:10]) + ("…" if len(retry) > 10 else "") + "）")
    todo += [(d, True) for d in retry]
    if refresh:
        retried = {d["id"] for d in retry}
        done = [d for d in dishes if (raw_dir / f"{d['id']}.json").exists() and d["id"] not in retried]
        done.sort(key=lambda d: (raw_dir / f"{d['id']}.json").stat().st_mtime)
        todo += [(d, True) for d in done[:refresh]]
    new = 0
    for d, fresh in todo:
        if deadline and _t.time() > deadline:
            print("已到時間上限，下次執行會從這裡接著爬。")
            break
        out = raw_dir / f"{d['id']}.json"
        old = json.loads(out.read_text(encoding="utf-8")) if out.exists() else []
        got = [r.__dict__ for r in crawl_dish(None, d["name"], split(d["aliases"]), per, fresh=fresh, category=d["category"])]
        seen = {r["url"] for r in old}
        names = split(d["aliases"])
        added = [r for r in got if r["url"] not in seen]
        # 標題對不上料理的食譜不佔名額（舊資料裡的也一併清掉）
        merged = [r for r in added + old if analysis.title_relevant(r["title"], d["name"], names, d["category"])][: config.CRAWL_KEEP_PER_DISH]
        out.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
        os.utime(out)   # 記錄這次更新時間，讓每日更新輪流處理不同料理
        searched[d["id"]] = "、".join([d["name"], *split(d["aliases"])])
        searched_path.write_text(json.dumps(searched, ensure_ascii=False, indent=0), encoding="utf-8")
        new += len(added)
        print(f"{d['id']} {d['name']}: {'更新' if fresh else '新爬'} +{len(added)} 份（共 {len(merged)} 份）")
    done = len(list(raw_dir.glob("D*.json")))
    return {"dishes_done": done, "dishes_total": len(dishes), "new_recipes": new}


def images(con, per_recipe: int = 1, **_):
    import requests
    config.IMG_DIR.mkdir(parents=True, exist_ok=True)
    n = 0
    known = {r[0] for r in con.execute("SELECT id FROM dish")}
    for path in sorted((config.RAW_DIR / "recipes").glob("D*.json")):
        dish_id = path.stem
        if dish_id not in known:
            continue   # 料理已從清單移除
        for r in json.loads(path.read_text(encoding="utf-8")):
            rid = con.execute("SELECT id FROM recipe WHERE url=? AND dish_id=?", (r["url"], dish_id)).fetchone()
            if not rid:
                continue   # 食譜沒被採用（標題對不上料理），照片也不用
            for url in r["images"][:per_recipe]:
                name = hashlib.sha1(url.encode()).hexdigest()[:16] + ".jpg"
                dest = config.IMG_DIR / dish_id / name
                if not dest.exists():
                    try:
                        resp = requests.get(url, timeout=20, headers={"User-Agent": config.USER_AGENT})
                        resp.raise_for_status()
                    except Exception as e:
                        print("[image]", url, e)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(resp.content)
                if not con.execute("SELECT 1 FROM photo WHERE path=?", (str(dest.relative_to(config.ROOT)),)).fetchone():
                    con.execute("INSERT INTO photo(dish_id, recipe_id, path, url) VALUES(?,?,?,?)",
                                (dish_id, rid[0] if rid else None, str(dest.relative_to(config.ROOT)), url))
                    n += 1
    return {"photos": n}


def wiki_photos_db(con, **_):
    """把 wiki_photos.json 找到的維基／Openverse 圖片下載下來，加入照片表（沒有對應食譜），讓 CLIP 也能比對。"""
    import requests
    path = config.ROOT / "docs" / "data" / "wiki_photos.json"
    if not path.exists():
        return {"photos": 0}
    n = 0
    known = {r[0] for r in con.execute("SELECT id FROM dish")}
    items = list(json.loads(path.read_text(encoding="utf-8")).items())
    extra_p = path.parent / "wiki_extra.json"
    if extra_p.exists():   # 照片太少的料理另外補的照片
        items += [(k, w) for k, ws in json.loads(extra_p.read_text(encoding="utf-8")).items() if not k.startswith("_") for w in ws]
    for dish_id, w in items:
        if dish_id not in known:
            continue   # 料理已從清單移除
        # 檔名跟著圖片網址變，換圖時不會沿用舊的下載檔
        dest = config.IMG_DIR / dish_id / ("wiki_" + hashlib.sha1(w["url"].encode()).hexdigest()[:10] + ".jpg")
        rel = str(dest.relative_to(config.ROOT))
        if not dest.exists():
            try:
                r = requests.get(w["url"], timeout=30, headers={"User-Agent": config.USER_AGENT})
                r.raise_for_status()
            except Exception as e:
                print("[wiki image]", w["url"], e)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(r.content)
        if not con.execute("SELECT 1 FROM photo WHERE path=?", (rel,)).fetchone():
            con.execute("INSERT INTO photo(dish_id, recipe_id, path, url) VALUES(?,?,?,?)", (dish_id, None, rel, w["url"]))
            n += 1
    return {"photos": n}


def parse_recipes(con, **_):
    lx = load()
    n = dropped = 0
    names = {r["id"]: (r["name"], split(r["aliases"]), r["category"]) for r in con.execute("SELECT id, name, aliases, category FROM dish")}
    for path in sorted((config.RAW_DIR / "recipes").glob("D*.json")):
        dish_id = path.stem
        if dish_id not in names:
            continue   # 料理已從清單移除（例：關廟麵改列為食材），舊的爬取檔不再採用
        for r in json.loads(path.read_text(encoding="utf-8")):
            if not analysis.title_relevant(r["title"], *names[dish_id]):
                dropped += 1   # 標題對不上料理（搜尋結果只沾到一兩個字），不採用
                continue
            if con.execute("SELECT 1 FROM recipe WHERE url=?", (r["url"],)).fetchone():
                continue
            steps = analysis.norm_steps(r["steps"])
            mins = analysis.parse_iso_duration(r["total_time"])
            cur = con.execute("""INSERT INTO recipe(dish_id,source,url,title,author,servings,minutes,description,fetched_at)
                                 VALUES(?,?,?,?,?,?,?,?,?)""",
                              (dish_id, r["source"], r["url"], r["title"], r["author"], analysis.parse_servings(r["servings"]),
                               mins, r["description"], datetime.now(timezone.utc).isoformat(timespec="seconds")))
            rid = cur.lastrowid
            for line in (x for raw in r["ingredients"] for x in split_line(raw)):
                if is_section(line):
                    continue
                p = parse_line(line, lx)
                con.execute("INSERT INTO recipe_ingredient(recipe_id,raw,name,qty,unit,grams,is_optional,basis) VALUES(?,?,?,?,?,?,?,?)",
                            (rid, p.raw, p.name, p.qty, p.unit, p.grams, int(p.optional), p.basis))
            for i, s in enumerate(steps, 1):
                m = analysis.step_digest(s, lx)
                con.execute("INSERT INTO recipe_step VALUES(?,?,?,?,?,?,?,?)",
                            (rid, i, s, m["heat"], m["tool"], m["minutes"], "、".join(m["actions"]), "、".join(m["items"])))
            methods = analysis.methods_of(steps)
            for m in methods:
                con.execute("INSERT OR IGNORE INTO recipe_method VALUES(?,?)", (rid, m))
            for e in analysis.equipment_of(r["title"], steps, methods):
                con.execute("INSERT OR IGNORE INTO recipe_equipment(recipe_id, equipment) VALUES(?,?)", (rid, e))
            n += 1
    return {"recipes": n, "dropped_unrelated": dropped}


def normalize(con, **_):
    """補齊：用目前的同義詞表與份量換算表重新解析所有食材行（表更新後舊食譜也跟著更新）、
    重算每份食譜的廚具、估計缺少的製作時間。"""
    lx = load()
    fixed = regrams = 0
    for r in con.execute("SELECT id, raw, name, qty, unit, grams, basis FROM recipe_ingredient").fetchall():
        if is_section(r["raw"]):   # 區段標題的規則更新後，舊食譜裡被當成食材的標題一併拿掉
            con.execute("DELETE FROM recipe_ingredient WHERE id=?", (r["id"],))
            continue
        p = parse_line(r["raw"], lx)
        if (p.name, p.qty, p.unit, p.grams, p.basis) != (r["name"], r["qty"], r["unit"], r["grams"], r["basis"]):
            con.execute("UPDATE recipe_ingredient SET name=?, qty=?, unit=?, grams=?, basis=? WHERE id=?",
                        (p.name, p.qty, p.unit, p.grams, p.basis, r["id"]))
            fixed += bool(p.name and not r["name"])
            regrams += bool(p.grams and not r["grams"])
    con.execute("DELETE FROM recipe_equipment")
    for r in con.execute("SELECT id, title FROM recipe").fetchall():
        steps = [x[0] for x in con.execute("SELECT text FROM recipe_step WHERE recipe_id=? ORDER BY no", (r["id"],))]
        methods = [x[0] for x in con.execute("SELECT method FROM recipe_method WHERE recipe_id=?", (r["id"],))]
        con.executemany("INSERT OR IGNORE INTO recipe_equipment(recipe_id, equipment) VALUES(?,?)",
                        [(r["id"], e) for e in analysis.equipment_of(r["title"], steps, methods)])
    est = 0
    for r in con.execute("SELECT id FROM recipe WHERE minutes IS NULL").fetchall():
        steps = [x[0] for x in con.execute("SELECT text FROM recipe_step WHERE recipe_id=? ORDER BY no", (r["id"],))]
        methods = [x[0] for x in con.execute("SELECT method FROM recipe_method WHERE recipe_id=?", (r["id"],))]
        n_ing = con.execute("SELECT count(*) FROM recipe_ingredient WHERE recipe_id=?", (r["id"],)).fetchone()[0]
        con.execute("UPDATE recipe SET minutes=?, minutes_estimated=1 WHERE id=?", (analysis.estimate_minutes(steps, methods, n_ing), r["id"]))
        est += 1
    unmapped = con.execute("SELECT raw, count(*) c FROM recipe_ingredient WHERE name IS NULL GROUP BY raw ORDER BY c DESC LIMIT 30").fetchall()
    if unmapped:
        print("最常對不到的食材寫法（考慮加進同義詞表）：", "、".join(f"{u['raw']}×{u['c']}" for u in unmapped))
    return {"remapped": fixed, "new_grams": regrams, "time_estimated": est}


def filter_images(con, min_side: int = 256, max_ratio: float = 2.5, **_):
    from PIL import Image
    seen, dropped = {}, 0
    for p in con.execute("SELECT id, path FROM photo").fetchall():
        f = config.ROOT / p["path"]
        try:
            with Image.open(f) as im:
                w, h = im.size
                small = im.convert("L").resize((8, 8))
                px = list(small.getdata())
        except Exception:
            con.execute("UPDATE photo SET keep=0 WHERE id=?", (p["id"],))
            dropped += 1
            continue
        avg = sum(px) / 64
        ahash = "".join("1" if v > avg else "0" for v in px)
        bad = min(w, h) < min_side or max(w, h) / min(w, h) > max_ratio or ahash in seen
        seen.setdefault(ahash, p["id"])
        con.execute("UPDATE photo SET keep=?, width=?, height=? WHERE id=?", (0 if bad else 1, w, h, p["id"]))
        dropped += bad
    return {"dropped": dropped}


def nutrition_compute(con, **_):
    table = nutrition.per100g(con)
    if not table:
        print("沒有營養對照資料，略過（見 README 的營養資料說明）。")
        return {"recipes": 0}
    lx = load()
    minor = {n for n, g in lx.group.items() if g in ("調味料", "中藥材與香料")} | config.PANTRY
    per_dish: dict[str, list] = {}
    for r in con.execute("SELECT id, dish_id, servings FROM recipe").fetchall():
        # 白米寫成「白飯」時用煮熟的白飯計算（tsfe/ingredients.py 的 nutrition_key）
        items = [(nutrition_key(x["name"], x["raw"]), x["grams"])
                 for x in con.execute("SELECT name, raw, grams FROM recipe_ingredient WHERE recipe_id=?", (r["id"],))]
        methods = [x[0] for x in con.execute("SELECT method FROM recipe_method WHERE recipe_id=?", (r["id"],))]
        res = nutrition.recipe_nutrition(items, r["servings"], analysis.main_method(methods) == "炸", table, minor)
        if res:
            con.execute("INSERT OR REPLACE INTO recipe_nutrition(recipe_id,kcal,protein,fat,carb,coverage,fiber,sodium) VALUES(?,?,?,?,?,?,?,?)",
                        (r["id"], res["kcal"], res["protein"], res["fat"], res["carb"], res["coverage"], res["fiber"], res["sodium"]))
            per_dish.setdefault(r["dish_id"], []).append(res)
    n = 0
    for dish_id, rows in per_dish.items():
        s = nutrition.dish_summary(rows)
        if s:
            con.execute("INSERT OR REPLACE INTO dish_nutrition(dish_id,kcal,protein,fat,carb,confidence,n_recipes,fiber,sodium) VALUES(?,?,?,?,?,?,?,?,?)",
                        (dish_id, s["kcal"], s["protein"], s["fat"], s["carb"], s["confidence"], s["n_recipes"], s["fiber"], s["sodium"]))
            n += 1
    return {"dishes": n}


def dish_stats(con, **_):
    n = 0
    for d in con.execute("SELECT id FROM dish").fetchall():
        recs = con.execute("SELECT id, minutes, servings FROM recipe WHERE dish_id=?", (d["id"],)).fetchall()
        if not recs:
            continue
        cnt: dict[str, int] = {}
        for r in recs:
            for (name,) in con.execute("SELECT DISTINCT name FROM recipe_ingredient WHERE recipe_id=? AND name IS NOT NULL", (r["id"],)):
                cnt[name] = cnt.get(name, 0) + 1
        con.execute("DELETE FROM dish_ingredient_stat WHERE dish_id=?", (d["id"],))
        con.executemany("INSERT INTO dish_ingredient_stat VALUES(?,?,?,?)",
                        [(d["id"], k, v / len(recs), int(v / len(recs) >= config.CORE_RATIO and k not in config.PANTRY)) for k, v in cnt.items()])
        methods = [m[0] for m in con.execute("SELECT method FROM recipe_method JOIN recipe ON recipe.id=recipe_id WHERE dish_id=?", (d["id"],))]
        # 每份食譜先決定自己的主要做法，再取最多食譜採用的那個（避免只有一份食譜炸了紅蔥頭就變成炸物）
        per_recipe = []
        for r in recs:
            # 這份食譜的主要做法＝出現在最多步驟裡的那個做法（同次數再依代表性排序）
            mcnt: dict[str, int] = {}
            for (acts,) in con.execute("SELECT actions FROM recipe_step WHERE recipe_id=?", (r["id"],)):
                for a in split(acts):
                    if a in config.METHODS:
                        mcnt[a] = mcnt.get(a, 0) + 1
            if mcnt:
                top = max(mcnt.values())
                per_recipe.append(analysis.main_method([m for m, c in mcnt.items() if c == top]))
        main = max(set(per_recipe), key=per_recipe.count) if per_recipe else None
        mins = statistics.median([r["minutes"] for r in recs if r["minutes"]] or [0]) or None
        serv = statistics.median([r["servings"] for r in recs if r["servings"]] or [0]) or None
        n_steps = statistics.median([con.execute("SELECT count(*) FROM recipe_step WHERE recipe_id=?", (r["id"],)).fetchone()[0] for r in recs])
        n_ing = sum(1 for v in cnt.values() if v / len(recs) >= config.CORE_RATIO)
        diff = analysis.difficulty(mins, int(n_steps), n_ing, list(set(methods)))
        con.execute("UPDATE dish SET main_method=?, minutes_median=?, servings_median=?, difficulty=? WHERE id=?", (main, mins, serv, diff, d["id"]))
        # 代表食譜：核心食材覆蓋最多、步驟最完整的那份
        best = max(recs, key=lambda r: (con.execute(
            "SELECT count(*) FROM recipe_ingredient ri JOIN dish_ingredient_stat s ON s.name=ri.name AND s.dish_id=? AND s.is_core=1 WHERE ri.recipe_id=?",
            (d["id"], r["id"])).fetchone()[0], con.execute("SELECT count(*) FROM recipe_step WHERE recipe_id=?", (r["id"],)).fetchone()[0]))
        con.execute("UPDATE recipe SET is_representative=(id=?) WHERE dish_id=?", (best["id"], d["id"]))
        n += 1
    return {"dishes": n}


def tag_dishes(con, **_):
    n = 0
    for d in con.execute("SELECT id, name, category, region, seed_ingredients, main_method FROM dish").fetchall():
        ings = [r[0] for r in con.execute("SELECT name FROM dish_ingredient_stat WHERE dish_id=? AND ratio>=0.3", (d["id"],))] or split(d["seed_ingredients"])
        steps = " ".join(r[0] for r in con.execute("SELECT text FROM recipe_step JOIN recipe ON recipe.id=recipe_id WHERE dish_id=?", (d["id"],)))
        methods = [r[0] for r in con.execute("SELECT DISTINCT method FROM recipe_method JOIN recipe ON recipe.id=recipe_id WHERE dish_id=?", (d["id"],))]
        tags = analysis.auto_tags(d["name"], ings, steps, methods, d["main_method"], d["category"], d["region"])
        con.execute("DELETE FROM dish_tag WHERE dish_id=? AND source='rule'", (d["id"],))
        for kind, vals in tags.items():
            for v in vals:
                con.execute("INSERT OR IGNORE INTO dish_tag VALUES(?,?,?, 'rule')", (d["id"], kind, v))
        n += 1
    manual = config.SEED_DIR / "tags_manual.csv"
    if manual.exists():
        with open(manual, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                con.execute("INSERT OR REPLACE INTO dish_tag VALUES(?,?,?, 'manual')", (r["dish_id"], r["kind"], r["tag"]))
    return {"dishes": n}


def embedding_build(con, model: str = config.DEFAULT_MODEL, **_):
    from .embedding import build
    return build(con, model)


STEPS = {
    "load_seed": load_seed, "load_sources": load_sources, "map_ingredients": map_ingredients, "crawl": crawl,
    "parse_recipes": parse_recipes, "images": images, "wiki_photos_db": wiki_photos_db, "normalize": normalize, "filter_images": filter_images,
    "nutrition.compute": nutrition_compute, "dish_stats": dish_stats, "tag_dishes": tag_dishes, "embedding.build": embedding_build,
}
