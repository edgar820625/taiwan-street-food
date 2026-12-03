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

import numpy as np

from . import config, db
from .search import Engine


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
            steps = [{"heat": x["heat"], "tool": x["tool"], "min": x["minutes"]}
                     for x in con.execute("SELECT heat, tool, minutes FROM recipe_step WHERE recipe_id=? ORDER BY no", (r["id"],))]
            methods = [x[0] for x in con.execute("SELECT method FROM recipe_method WHERE recipe_id=?", (r["id"],))]
            n = con.execute("SELECT kcal, coverage FROM recipe_nutrition WHERE recipe_id=?", (r["id"],)).fetchone()
            recipes.setdefault(r["dish_id"], []).append({
                "source": r["source"], "url": r["url"], "title": r["title"], "author": r["author"], "servings": r["servings"],
                "minutes": r["minutes"], "estimated": bool(r["minutes_estimated"]), "rep": bool(r["is_representative"]),
                "fetched": (r["fetched_at"] or "")[:10], "ingredients": ings, "steps": steps, "methods": methods,
                "kcal": n["kcal"] if n else None, "coverage": n["coverage"] if n else None})

    wiki_path = out / "wiki_photos.json"
    wiki = json.loads(wiki_path.read_text(encoding="utf-8")) if wiki_path.exists() else {}
    dishes = [{
        "id": d.id, "name": d.name, "category": d.category, "scope": d.scope, "region": d.region,
        "aliases": d.aliases, "ingredients": d.ingredients, "core": sorted(d.core), "methods": d.methods,
        "main_method": d.main_method, "minutes": d.minutes, "servings": d.servings, "difficulty": d.difficulty,
        "tags": d.tags, "nutrition": d.nutrition, "photo": first_photo.get(d.id) or (wiki.get(d.id) or {}).get("url"), "n_recipes": len(recipes.get(d.id, [])),
    } for d in e.dishes]
    lx = e.lx
    ingredients = {"alias": lx.alias, "parent": lx.parent, "group": lx.group,
                   "children": {k: sorted(v) for k, v in lx.children.items()}}
    dump = lambda name, obj: (out / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    dump("dishes.json", dishes)
    dump("ingredients.json", ingredients)
    dump("recipes.json", recipes)

    # 照片向量（瀏覽器用的 CLIP ViT-B/32）
    n_photos = 0
    emb = config.EMB_DIR / config.BROWSER_MODEL
    if has_recipes and (emb / "photo.npy").exists():
        vec = np.load(emb / "photo.npy")
        ids = json.loads((emb / "ids.json").read_text(encoding="utf-8"))
        urls = {r["id"]: (r["url"], r["recipe_url"]) for r in con.execute(
            "SELECT photo.id, photo.url, recipe.url recipe_url FROM photo LEFT JOIN recipe ON recipe.id=photo.recipe_id")}
        q = np.clip(np.round(vec * 127), -127, 127).astype(np.int8)
        (out / "photo_vecs.bin").write_bytes(q.tobytes())
        dump("photos.json", {"dim": int(vec.shape[1]), "scale": 127, "model": "Xenova/clip-vit-base-patch32",
                             "items": [{"dish": d, "url": urls.get(pid, (None, None))[0], "recipe": urls.get(pid, (None, None))[1] or (wiki.get(d) or {}).get("page")}
                                       for pid, d in zip(ids["photo_id"], ids["photo_dish"])]})
        n_photos = len(ids["photo_id"])
        rv = np.load(emb / "recipe_text.npy")
        (out / "recipe_vecs.bin").write_bytes(np.clip(np.round(rv * 127), -127, 127).astype(np.int8).tobytes())
        dump("recipe_vecs.json", {"dim": int(rv.shape[1]), "scale": 127, "dish": ids["recipe_dish"]})
    else:
        for f in ("photo_vecs.bin", "photos.json", "recipe_vecs.bin", "recipe_vecs.json"):
            (out / f).unlink(missing_ok=True)

    meta = {"pantry": sorted(config.PANTRY), "textures": config.TEXTURES, "flavors": config.FLAVORS, "aromas": config.AROMAS,
            "intensity": config.INTENSITY, "methods": config.METHODS, "difficulty": config.DIFFICULTY,
            "weights": config.WEIGHTS, "from_db": has_recipes, "photos": n_photos,
            "dishes_with_recipes": sum(1 for v in recipes.values() if v), "recipes": sum(len(v) for v in recipes.values()),
            "dishes_with_nutrition": sum(1 for d in dishes if d["nutrition"]),
            "dishes_with_photo": sum(1 for d in dishes if d["photo"]),
            "visual": {"cap": config.VISUAL_SAME_CATEGORY_CAP, "margin": config.VISUAL_EXCLUDE_MARGIN, "image_mix": config.IMAGE_MIX}}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return {k: meta[k] for k in ("from_db", "recipes", "dishes_with_recipes", "dishes_with_nutrition", "dishes_with_photo", "photos")}
