"""匯出 GitHub Pages 網站用的資料（docs/data/）。

- dishes.json        料理（跑完管線後會帶核心食材、做法、時間、難易度、標籤、營養、代表照片）
- ingredients.json   同義詞與上位食材
- meta.json          詞彙、權重、資料狀態
- recipes.json       每道料理的食譜摘要：來源、作者、連結、份數、時間、食材與克數、步驟的火候器具
                     （不轉載步驟全文，網站只連回原始食譜）
- photos.json + photo_vecs.bin
                     照片網址與 CLIP ViT-B/32 向量（int8），讓網站在瀏覽器裡做照片搜尋與外觀相似
"""
from __future__ import annotations

import json
import re

import numpy as np

from . import config, db, nutrition
from .search import Engine



def multi_dish_title(title: str) -> bool:
    """食譜標題或檔名列了兩樣以上的菜（「滷蛋、鯖魚、四季豆玉米筍、時蔬便當」「Food 雞湯, 豆干, 滷蛋…」）。"""
    t = re.sub(r"[\(（【\[].*?[\)）】\]]", "", title or "")
    return len([x for x in re.split(r"[、，,＋+&＆／/]", t) if x.strip()]) >= 2

STAPLE_GROUPS = {"麵條與米製品", "穀物與澱粉"}


def variant_title(title: str, d, lx) -> bool:
    """變化版食譜：標題多了一樣這道菜本來沒有的主食（「泡麵灌湯小籠包」「小籠包披薩」）。"""
    names = [d.name, *d.aliases]
    for w, std in lx.alias.items():
        if len(w) >= 2 and w in title and lx.group.get(std) in STAPLE_GROUPS and std not in d.core \
                and not any(w in n or std in n for n in names):
            return True
    return bool(re.search(r"披薩|pizza|漢堡|三明治|吐司|便當", title, re.I)) and not any(re.search(r"披薩|漢堡|三明治|吐司|便當", n) for n in names)


def export() -> dict:
    out = config.ROOT / "docs" / "data"
    out.mkdir(parents=True, exist_ok=True)
    con = db.connect() if config.DB_PATH.exists() else None
    if con is not None:
        db.init(con)
    has_recipes = bool(con is not None and con.execute("SELECT count(*) FROM recipe").fetchone()[0])
    e = Engine(con if has_recipes else None)

    first_photo: dict[str, str] = {}
    recipes: dict[str, list] = {}
    if has_recipes:
        for p in con.execute("SELECT dish_id, url FROM photo WHERE keep=1 AND url IS NOT NULL ORDER BY id"):
            first_photo.setdefault(p["dish_id"], p["url"])
        for r in con.execute("SELECT * FROM recipe ORDER BY dish_id, is_representative DESC, id"):
            ings = [{"raw": x["raw"], "name": x["name"], "g": round(x["grams"]) if x["grams"] else None}
                    for x in con.execute("SELECT raw, name, grams FROM recipe_ingredient WHERE recipe_id=?", (r["id"],))]
            steps = [{"act": x["actions"], "items": x["items"], "heat": x["heat"], "tool": x["tool"], "min": x["minutes"]}
                     for x in con.execute("SELECT actions, items, heat, tool, minutes FROM recipe_step WHERE recipe_id=? ORDER BY no", (r["id"],))]
            methods = [x[0] for x in con.execute("SELECT method FROM recipe_method WHERE recipe_id=?", (r["id"],))]
            n = con.execute("SELECT kcal, coverage FROM recipe_nutrition WHERE recipe_id=?", (r["id"],)).fetchone()
            recipes.setdefault(r["dish_id"], []).append({
                "source": r["source"], "url": r["url"], "title": r["title"], "author": r["author"], "servings": r["servings"],
                "minutes": r["minutes"], "estimated": bool(r["minutes_estimated"]), "rep": bool(r["is_representative"]),
                "fetched": (r["fetched_at"] or "")[:10], "ingredients": ings, "steps": steps, "methods": methods,
                "kcal": n["kcal"] if n else None, "coverage": n["coverage"] if n else None,
                "servings_est": None if r["servings"] else nutrition.estimate_servings([(x["name"], x["g"]) for x in ings])})

    wiki_path = out / "wiki_photos.json"
    wiki = json.loads(wiki_path.read_text(encoding="utf-8")) if wiki_path.exists() else {}
    dishes = [{
        "id": d.id, "name": d.name, "category": d.category, "scope": d.scope, "region": d.region,
        "aliases": d.aliases, "ingredients": d.ingredients, "core": sorted(d.core), "ratio": {i: round(x, 2) for i, x in d.ratio.items() if i not in d.core}, "fridge_core": sorted(d.fridge_core), "sauces": sorted(d.sauces - config.PANTRY), "methods": d.methods,
        "main_method": d.main_method, "minutes": d.minutes, "servings": d.servings, "difficulty": d.difficulty,
        "tags": d.tags, "nutrition": d.nutrition, "photo": first_photo.get(d.id) or (wiki.get(d.id) or {}).get("url"), "n_recipes": len(recipes.get(d.id, [])),
    } for d in e.dishes]
    lx = e.lx
    dish_by_id = {d.id: d for d in e.dishes}
    ingredients = {"alias": lx.alias, "parent": lx.parent, "group": lx.group,
                   "children": {k: sorted(v) for k, v in lx.children.items()}}
    dump = lambda name, obj: (out / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    dump("dishes.json", dishes)
    dump("ingredients.json", ingredients)
    dump("recipes.json", recipes)

    # 照片向量（瀏覽器用的 CLIP ViT-B/32）
    # 同一道料理的照片先互相比對：跟其他照片都不像的（例如搜尋混進做法不同的食譜）不放上網站，
    # 剩下的依「最像這道菜」排序，第一張當主圖。
    n_photos = n_dropped = n_nonfood = 0
    emb = config.EMB_DIR / config.BROWSER_MODEL
    if has_recipes and (emb / "photo.npy").exists():
        vec = np.load(emb / "photo.npy")
        ids = json.loads((emb / "ids.json").read_text(encoding="utf-8"))
        meta_p = {r["id"]: dict(r) for r in con.execute(
            "SELECT photo.id, photo.url, photo.recipe_id, recipe.url recipe_url, recipe.title, recipe.author, recipe.source "
            "FROM photo LEFT JOIN recipe ON recipe.id=photo.recipe_id")}
        name_vec = np.load(emb / "dish_name.npy") if (emb / "dish_name.npy").exists() else np.zeros((0, vec.shape[1]))
        name_row = {d: i for i, d in enumerate(ids.get("dish_id", []))} if len(name_vec) == len(ids.get("dish_id", [])) else {}
        # 不是食物的照片（招牌、店面、街景、人物…）：CLIP 和 PHOTO_CONCEPTS 比較
        nonfood = np.zeros(len(vec), dtype=bool)
        p_non = np.zeros(len(vec))
        if (emb / "concepts.npy").exists():
            cv = np.load(emb / "concepts.npy")
            is_food = np.array(json.loads((emb / "concepts.json").read_text(encoding="utf-8"))["food"])
            if cv.shape[1] == vec.shape[1] and len(is_food) == len(cv):
                logits = 100 * (vec @ cv.T)
                pr = np.exp(logits - logits.max(1, keepdims=True))
                pr /= pr.sum(1, keepdims=True)
                p_non = pr[:, ~is_food].sum(1)
                nonfood = p_non > config.NONFOOD_PROB
        nonfood_list = []
        by_dish: dict[str, list[int]] = {}
        for i, d in enumerate(ids["photo_dish"]):
            by_dish.setdefault(d, []).append(i)
        keep_rows: list[int] = []
        gallery: dict[str, list] = {}
        for d, rows_i in by_dish.items():
            m = vec[rows_i]
            if len(rows_i) >= 3:
                centroid = m.sum(0)
                loo = [(centroid - m[k]) / max(np.linalg.norm(centroid - m[k]), 1e-9) for k in range(len(rows_i))]
                sim = np.array([float(m[k] @ loo[k]) for k in range(len(rows_i))])
                ok = sim >= min(config.PHOTO_OUTLIER_SIM, float(np.median(sim)) - config.PHOTO_OUTLIER_MARGIN)
            else:
                sim, ok = np.ones(len(rows_i)), np.ones(len(rows_i), dtype=bool)
            # 主圖：像這道菜（和其他照片相似）＋主角就是這道菜（和「○○的特寫照片」相似），
            # 標題列了好幾道菜的照片（便當、整桌菜）扣分
            tsim = m @ name_vec[name_row[d]] if d in name_row else np.zeros(len(rows_i))
            titles = [(meta_p.get(ids["photo_id"][r], {}).get("title") or (wiki.get(d) or {}).get("file") or "") for r in rows_i]
            dd = dish_by_id.get(d)
            rank = sim + config.PHOTO_MAIN_TEXT_WEIGHT * tsim \
                - config.PHOTO_MAIN_MULTI_PENALTY * np.array([multi_dish_title(t) for t in titles]) \
                - config.PHOTO_MAIN_VARIANT_PENALTY * np.array([dd is not None and variant_title(t, dd, lx) for t in titles])
            order = sorted(range(len(rows_i)), key=lambda k: -rank[k])
            for k in order:
                # 只檢查維基／Openverse 的圖（沒有對應食譜）；Cookpad 食譜照片幾乎都是菜，CLIP 偶爾會把色彩鮮豔的菜誤判
                if nonfood[rows_i[k]] and meta_p.get(ids["photo_id"][rows_i[k]], {}).get("recipe_id") is None:
                    p0 = meta_p.get(ids["photo_id"][rows_i[k]], {})
                    nonfood_list.append((d, p0.get("title") or (wiki.get(d) or {}).get("file") or "", p0.get("url") or "", round(float(p_non[rows_i[k]]), 3)))
                    n_dropped += 1
                    continue
                if not ok[k]:
                    n_dropped += 1
                    continue
                keep_rows.append(rows_i[k])
                p = meta_p.get(ids["photo_id"][rows_i[k]], {})
                wiki_item = (wiki.get(d) or {}) if p.get("recipe_id") is None else {}
                gallery.setdefault(d, []).append({
                    "url": p.get("url"), "recipe": p.get("recipe_url") or wiki_item.get("page"),
                    "title": p.get("title") or wiki_item.get("file"), "author": p.get("author") or wiki_item.get("author"),
                    "source": p.get("source") or (wiki_item.get("source", "維基共享資源") if wiki_item else None),
                    "license": wiki_item.get("license"), "note": wiki_item.get("note")})
        q = np.clip(np.round(vec[keep_rows] * 127), -127, 127).astype(np.int8)
        (out / "photo_vecs.bin").write_bytes(q.tobytes())
        items = []
        for r in keep_rows:
            p = meta_p.get(ids["photo_id"][r], {})
            d = ids["photo_dish"][r]
            items.append({"dish": d, "url": p.get("url"), "recipe": p.get("recipe_url") or (wiki.get(d) or {}).get("page")})
        dump("photos.json", {"dim": int(vec.shape[1]), "scale": 127, "model": "Xenova/clip-vit-base-patch32", "items": items})
        dump("gallery.json", gallery)
        for x in dishes:   # 主圖改用「最像這道菜」的照片；照片全被排除的料理不顯示主圖
            if gallery.get(x["id"]):
                x["photo"] = gallery[x["id"]][0]["url"]
            elif x["id"] in by_dish:
                x["photo"] = None
        # 被判定不是食物的照片列出來，方便人工檢查（看錯的可以調 NONFOOD_PROB）
        dump("photo_nonfood.json", [{"dish": a, "title": b, "url": c, "p_nonfood": e} for a, b, c, e in sorted(nonfood_list, key=lambda r: -r[3])])
        n_nonfood = len(nonfood_list)
        dump("dishes.json", dishes)
        n_photos = len(keep_rows)
        rv = np.load(emb / "recipe_text.npy")
        (out / "recipe_vecs.bin").write_bytes(np.clip(np.round(rv * 127), -127, 127).astype(np.int8).tobytes())
        dump("recipe_vecs.json", {"dim": int(rv.shape[1]), "scale": 127, "dish": ids["recipe_dish"]})
    else:
        for f in ("photo_vecs.bin", "photos.json", "recipe_vecs.bin", "recipe_vecs.json", "gallery.json"):
            (out / f).unlink(missing_ok=True)

    from .lexicon import PLACES
    meta = {"places": PLACES, "pantry": sorted(config.PANTRY), "textures": config.TEXTURES, "flavors": config.FLAVORS, "aromas": config.AROMAS,
            "intensity": config.INTENSITY, "methods": config.METHODS, "difficulty": config.DIFFICULTY,
            "weights": config.WEIGHTS, "from_db": has_recipes, "photos": n_photos, "photos_dropped": n_dropped, "photos_nonfood": n_nonfood,
            "dishes_with_recipes": sum(1 for v in recipes.values() if v), "recipes": sum(len(v) for v in recipes.values()),
            "dishes_with_nutrition": sum(1 for d in dishes if d["nutrition"]),
            "dishes_with_photo": sum(1 for d in dishes if d["photo"]),
            "visual": {"cap": config.VISUAL_SAME_CATEGORY_CAP, "margin": config.VISUAL_EXCLUDE_MARGIN, "image_mix": config.IMAGE_MIX, "image_w": config.IMAGE_W}}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return {k: meta[k] for k in ("from_db", "recipes", "dishes_with_recipes", "dishes_with_nutrition", "dishes_with_photo", "photos")}
