"""匯出 GitHub Pages 網站用的資料（docs/data/）。

沒有資料庫時只匯出種子清單；跑完管線後再匯出，會帶上核心食材、做法、時間、難易度、標籤與營養。
"""
from __future__ import annotations

import json

from . import config, db
from .search import Engine


def export() -> dict:
    out = config.ROOT / "docs" / "data"
    out.mkdir(parents=True, exist_ok=True)
    con = db.connect() if config.DB_PATH.exists() else None
    if con is not None:
        db.init(con)
    e = Engine(con)
    dishes = [{
        "id": d.id, "name": d.name, "category": d.category, "scope": d.scope, "region": d.region,
        "aliases": d.aliases, "ingredients": d.ingredients, "core": sorted(d.core), "methods": d.methods,
        "main_method": d.main_method, "minutes": d.minutes, "servings": d.servings, "difficulty": d.difficulty,
        "tags": d.tags, "nutrition": d.nutrition,
    } for d in e.dishes]
    lx = e.lx
    ingredients = {"alias": lx.alias, "parent": lx.parent, "group": lx.group,
                   "children": {k: sorted(v) for k, v in lx.children.items()}}
    (out / "dishes.json").write_text(json.dumps(dishes, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "ingredients.json").write_text(json.dumps(ingredients, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    meta = {"pantry": sorted(config.PANTRY), "textures": config.TEXTURES, "flavors": config.FLAVORS, "aromas": config.AROMAS,
            "intensity": config.INTENSITY, "methods": config.METHODS, "difficulty": config.DIFFICULTY,
            "weights": config.WEIGHTS, "from_db": bool(con is not None and con.execute("SELECT count(*) FROM recipe").fetchone()[0])}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"dishes": len(dishes), "aliases": len(lx.alias), "from_db": meta["from_db"]}
