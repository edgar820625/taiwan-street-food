"""匯出 GitHub Pages 網站用的資料（docs/data/）。

- dishes.json        料理（跑完管線後會帶核心食材、做法、時間、難易度、標籤、營養、代表照片）
- ingredients.json   同義詞與上位食材
- meta.json          詞彙、權重、資料狀態
- recipes.json       每道料理的食譜摘要：來源、作者、連結、份數、時間、食材與克數、步驟的火候器具
                     （不轉載步驟全文，網站只連回原始食譜）
- photos.json + photo_vecs.bin
                     照片網址與 Chinese-CLIP ViT-B/16 向量（int8），讓網站在瀏覽器裡做照片搜尋與外觀相似
"""
from __future__ import annotations

import json
import re

import numpy as np

from . import analysis, config, db, nutrition
from .search import Engine


def equip_code(sets: list[list[str]]) -> list[str]:
    """每份食譜用到的廚具，編成 analysis.EQUIPMENT 的位置字元（0–9、a…），讓 dishes.json 小一點。
    例：[["平底鍋／炒鍋", "湯鍋"], ["電鍋"]] → ["01", "2"]。網站 docs/assets/app.js 的 T.load 解回名稱。"""
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    return ["".join(digits[analysis.EQUIPMENT.index(e)] for e in s) for s in sets]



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


# 標題裡的「另一種吃法」字樣（三明治、炒飯、便當…）：和其他料理名稱一起用來判斷照片是不是別道菜
OTHER_FORM = re.compile(r"三明治|吐司|漢堡|便當|炒飯|炒麵|麵包|蛋糕|餅乾|濃湯|沙拉|披薩|焗")


GENERIC_NAMES = {"拼盤", "總匯", "小菜"}


def other_food_in_title(title: str, own: list[str], all_names: list[str] | dict[str, str], own_cat: str | None = None) -> list[str]:
    """標題扣掉這道料理的名稱／別名後，還出現的其他料理名稱或吃法字樣。
    all_names 可以是 {名稱: 分類}：同分類的料理名稱不算（「芋圓紅豆湯」「蓮藕蘿蔔排骨湯」仍是同一類吃法）；
    「配／佐／搭」後面的不算（杏仁茶配湯圓）；標題列了三道以上的菜（「Food 乾麵, 餛飩湯, 魚丸湯…」）一定算。"""
    raw = title or ""
    if len([x for x in re.split(r"[,，、]", raw) if x.strip()]) >= 3:
        return ["多道菜"]
    t = re.sub(r"\s+", "", raw)
    for n in sorted(own, key=len, reverse=True):
        t = t.replace(n, "")
    cats = all_names if isinstance(all_names, dict) else {}
    hits = []
    for w in all_names:
        i = t.find(w)
        if i < 0 or w in GENERIC_NAMES or any(w in n for n in own) or t[:i].endswith(("配", "佐", "搭")):
            continue
        if own_cat and cats.get(w) == own_cat:
            continue
        hits.append(w)
    return hits or OTHER_FORM.findall(t)


CLF_FILES = ("photo_clf.json", "photo_clf.bin", "dish_text_vecs.bin")


def dish_text_matrix(emb, ids: dict, cls: list[str], dim: int):
    """料理描述（Chinese-CLIP 用「一張○○的照片」）的 CLIP 文字向量（data/embeddings/<model>/dish_en.npy），排成 cls 的順序；沒有就回傳 None。"""
    f = emb / "dish_en.npy"
    dl = ids.get("dish_id", [])
    if not f.exists():
        return None
    E = np.load(f)
    if len(E) != len(dl) or E.shape[1] != dim:
        return None
    pos = {d: i for i, d in enumerate(dl)}
    T = np.stack([E[pos[c]] if c in pos else np.zeros(dim, np.float32) for c in cls]).astype(np.float32)
    return T if np.abs(T).sum() else None


def export_clf(out, P: np.ndarray, pdish: list[str], emb, ids: dict, dish_by_id: dict, dump) -> dict:
    """照片分類層（tsfe/photoclf.py）：交叉驗證挑參數，再用全部照片訓練，寫出
    photo_clf.json（料理順序、偏差、平均向量、權重）、photo_clf.bin（LDA 權重，int8，每列一個縮放）、
    dish_text_vecs.bin（英文描述文字向量，int8，用得到才寫）。"""
    from . import photoclf
    P = P / np.clip(np.linalg.norm(P, axis=1, keepdims=True), 1e-9, None)
    cls = sorted(set(pdish))
    ci = {c: i for i, c in enumerate(cls)}
    y = np.array([ci[d] for d in pdish])
    T = dish_text_matrix(emb, ids, cls, P.shape[1])
    query = np.array([dish_by_id.get(d) is not None and dish_by_id[d].scope == "台灣小吃" for d in pdish])
    cv = photoclf.cross_validate(P, y, len(cls), query, T)
    base = photoclf.baseline_cv(P, y, len(cls), query)
    best = cv["best"]
    m = photoclf.fit(P, y, len(cls), best["shrink"])
    sc = np.clip(np.abs(m["W"]).max(1), 1e-9, None) / 127
    (out / "photo_clf.bin").write_bytes(np.clip(np.round(m["W"] / sc[:, None]), -127, 127).astype(np.int8).tobytes())
    use_text = T is not None and best["c"] > 0
    if use_text:
        (out / "dish_text_vecs.bin").write_bytes(np.clip(np.round(T * 127), -127, 127).astype(np.int8).tobytes())
    else:
        (out / "dish_text_vecs.bin").unlink(missing_ok=True)
    r6 = lambda a: [round(float(x), 6) for x in a]
    dump("photo_clf.json", {"dim": int(P.shape[1]), "dish": cls, "w_scale": r6(sc), "b": r6(m["b"]), "g": r6(m["g"]),
                            "a": best["a"], "c": best["c"] if use_text else 0.0, "text": use_text, "text_scale": 127})
    summary = {"shrink": best["shrink"], "text_w": best["text_w"] if use_text else 0.0, "conf": best["conf"],
               "conf_share": round(best["conf_share"], 3), "conf_acc": round(best["conf_acc"], 3) if best["conf_acc"] is not None else None,
               "cv": {k: round(v, 3) for k, v in best["stats"].items()}, "cv_baseline": {k: round(v, 3) for k, v in base.items()},
               "n_queries": best["n_queries"], "folds": best["folds"], "has_text": T is not None}
    print("照片分類層：", summary)
    print("\n".join(photoclf.report_lines(cv, base)))
    return summary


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
            # est：克數是估計的（單位通用值，或調味料「適量」的預設值），網站上標示「約」
            ings = [{"raw": x["raw"], "name": x["name"], "g": round(x["grams"], 1 if x["grams"] < 10 else None) if x["grams"] else None,
                     **({"est": 1} if x["grams"] and x["basis"] in ("default", "vague") else {})}
                    for x in con.execute("SELECT raw, name, grams, basis FROM recipe_ingredient WHERE recipe_id=?", (r["id"],))]
            steps = [{"act": x["actions"], "items": x["items"], "heat": x["heat"], "tool": x["tool"], "min": x["minutes"]}
                     for x in con.execute("SELECT actions, items, heat, tool, minutes FROM recipe_step WHERE recipe_id=? ORDER BY no", (r["id"],))]
            methods = [x[0] for x in con.execute("SELECT method FROM recipe_method WHERE recipe_id=?", (r["id"],))]
            equipment = [x[0] for x in con.execute("SELECT equipment FROM recipe_equipment WHERE recipe_id=?", (r["id"],))]
            n = con.execute("SELECT kcal, coverage FROM recipe_nutrition WHERE recipe_id=?", (r["id"],)).fetchone()
            recipes.setdefault(r["dish_id"], []).append({
                "source": r["source"], "url": r["url"], "title": r["title"], "author": r["author"], "servings": r["servings"],
                "minutes": r["minutes"], "estimated": bool(r["minutes_estimated"]), "rep": bool(r["is_representative"]),
                "fetched": (r["fetched_at"] or "")[:10], "ingredients": ings, "steps": steps, "methods": methods,
                "equipment": sorted(equipment, key=analysis.EQUIPMENT.index),
                "kcal": n["kcal"] if n else None, "coverage": n["coverage"] if n else None,
                "servings_est": None if r["servings"] else nutrition.estimate_servings([(x["name"], x["g"]) for x in ings])})

    wiki_path = out / "wiki_photos.json"
    wiki = json.loads(wiki_path.read_text(encoding="utf-8")) if wiki_path.exists() else {}
    # 自由授權照片的出處，依圖片網址查（每道料理的主要維基圖片＋照片太少時補的照片）
    extra_path = out / "wiki_extra.json"
    extra = json.loads(extra_path.read_text(encoding="utf-8")) if extra_path.exists() else {}
    free_by_url = {w["url"]: w for w in wiki.values() if w.get("url")}
    free_by_url.update({w["url"]: w for k, ws in extra.items() if not k.startswith("_") for w in ws if w.get("url")})
    dishes = [{
        "id": d.id, "name": d.name, "category": d.category, "scope": d.scope, "region": d.region,
        "aliases": d.aliases, "ingredients": d.ingredients, "core": sorted(d.core), "ratio": {i: round(x, 2) for i, x in d.ratio.items() if i not in d.core}, "fridge_core": sorted(d.fridge_core), "sauces": sorted(d.sauces - config.PANTRY), "methods": d.methods,
        "main_method": d.main_method, "minutes": d.minutes, "servings": d.servings, "difficulty": d.difficulty,
        "tags": d.tags, "nutrition": d.nutrition, "photo": first_photo.get(d.id) or (wiki.get(d.id) or {}).get("url"), "n_recipes": len(recipes.get(d.id, [])),
        "equip": equip_code(d.equip_sets),
    } for d in e.dishes]
    lx = e.lx
    dish_by_id = {d.id: d for d in e.dishes}
    ingredients = {"alias": lx.alias, "parent": lx.parent, "group": lx.group,
                   "children": {k: sorted(v) for k, v in lx.children.items()}}
    dump = lambda name, obj: (out / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    dump("dishes.json", dishes)
    dump("ingredients.json", ingredients)
    dump("recipes.json", recipes)

    # 照片向量（瀏覽器用的 Chinese-CLIP ViT-B/16）
    # 同一道料理的照片先互相比對：跟其他照片都不像的（例如搜尋混進做法不同的食譜）不放上網站，
    # 剩下的依「最像這道菜」排序，第一張當主圖。
    n_photos = n_dropped = n_nonfood = n_mislabel = 0
    clf_meta = None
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
        # 放錯料理的照片：和另一道料理的平均照片比自己這道的平均照片像得多（差 PHOTO_MISLABEL_GAP 以上），
        # 而且標題提到別道菜或別種吃法（「香腸炒飯」放在香腸、「炸排骨吐司四季豆三明治」放在炸四季豆）。
        # 只看外觀會誤刪本來就長得像的飲料，只看標題會誤刪「芋圓紅豆湯」這類仍以本道為主的照片，所以兩個條件都要成立。
        def ptitle(r):
            p0 = meta_p.get(ids["photo_id"][r], {})
            return p0.get("title") or free_by_url.get(p0.get("url"), {}).get("file") or ""
        own_names = {x.id: [x.name, *x.aliases] for x in e.dishes}
        own_cat = {x.id: x.category for x in e.dishes}
        name_cat: dict[str, str] = {}
        for x in e.dishes:
            for n in [x.name, *x.aliases]:
                if len(n) >= 2:
                    name_cat.setdefault(n, x.category)
        all_names = dict(sorted(name_cat.items(), key=lambda kv: -len(kv[0])))
        cols = sorted(by_dish)
        col_of = {x: k for k, x in enumerate(cols)}
        pcol = np.array([col_of[x] for x in ids["photo_dish"]])
        use = ~nonfood
        S = np.zeros((len(cols), vec.shape[1]), np.float32)
        np.add.at(S, pcol[use], vec[use])
        cnt = np.bincount(pcol[use], minlength=len(cols))
        M = S / np.clip(np.linalg.norm(S, axis=1, keepdims=True), 1e-9, None)
        mislabel = np.zeros(len(vec), dtype=bool)
        mislabel_list = []
        for r in range(len(vec)):
            own = pcol[r]
            if not use[r] or cnt[own] < 2:
                continue
            s = M @ vec[r]
            mine = S[own] - vec[r]   # 扣掉這張照片本身
            s[own] = float(mine @ vec[r]) / max(float(np.linalg.norm(mine)), 1e-9)
            s[cnt == 0] = -9
            top = int(np.argmax(s))
            if top == own or s[top] - s[own] < config.PHOTO_MISLABEL_GAP:
                continue
            hits = other_food_in_title(ptitle(r), own_names.get(cols[own], [cols[own]]), all_names, own_cat.get(cols[own]))
            if hits:
                mislabel[r] = True
                mislabel_list.append({"dish": cols[own], "name": own_names.get(cols[own], [""])[0], "title": ptitle(r),
                                      "url": meta_p.get(ids["photo_id"][r], {}).get("url"), "looks_like": own_names.get(cols[top], [""])[0],
                                      "gap": round(float(s[top] - s[own]), 3), "title_mentions": hits[:3]})
        n_mislabel = 0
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
            titles = [ptitle(r) for r in rows_i]
            dd = dish_by_id.get(d)
            rank = sim + config.PHOTO_MAIN_TEXT_WEIGHT * tsim \
                - config.PHOTO_MAIN_MULTI_PENALTY * np.array([multi_dish_title(t) for t in titles]) \
                - config.PHOTO_MAIN_VARIANT_PENALTY * np.array([dd is not None and variant_title(t, dd, lx) for t in titles])
            order = sorted(range(len(rows_i)), key=lambda k: -rank[k])
            # 放錯料理的照片拿掉，但每道料理至少留一張
            if all(mislabel[rows_i[k]] for k in order):
                mislabel[rows_i[order[0]]] = False
            for k in order:
                if mislabel[rows_i[k]]:
                    n_mislabel += 1
                    continue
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
                wiki_item = free_by_url.get(p.get("url"), {}) if p.get("recipe_id") is None else {}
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
            items.append({"dish": d, "url": p.get("url"), "recipe": p.get("recipe_url") or free_by_url.get(p.get("url"), {}).get("page")})
        dump("photos.json", {"dim": int(vec.shape[1]), "scale": 127, "model": config.BROWSER_MODEL_ID, "items": items})
        dump("gallery.json", gallery)
        for x in dishes:   # 主圖改用「最像這道菜」的照片；照片全被排除的料理不顯示主圖
            if gallery.get(x["id"]):
                x["photo"] = gallery[x["id"]][0]["url"]
            elif x["id"] in by_dish:
                x["photo"] = None
        # 被判定不是食物的照片列出來，方便人工檢查（看錯的可以調 NONFOOD_PROB）
        dump("photo_nonfood.json", [{"dish": a, "title": b, "url": c, "p_nonfood": e} for a, b, c, e in sorted(nonfood_list, key=lambda r: -r[3])])
        n_nonfood = len(nonfood_list)
        dump("photo_mislabel.json", sorted(mislabel_list, key=lambda x: -x["gap"]))
        dump("dishes.json", dishes)
        n_photos = len(keep_rows)
        try:
            clf_meta = export_clf(out, vec[keep_rows], [ids["photo_dish"][r] for r in keep_rows], emb, ids, dish_by_id, dump)
        except Exception as ex:   # 分類層失敗時網站退回原本的平均照片算法
            print("照片分類層失敗，略過：", ex)
            for f in CLF_FILES:
                (out / f).unlink(missing_ok=True)
        rv = np.load(emb / "recipe_text.npy")
        (out / "recipe_vecs.bin").write_bytes(np.clip(np.round(rv * 127), -127, 127).astype(np.int8).tobytes())
        dump("recipe_vecs.json", {"dim": int(rv.shape[1]), "scale": 127, "dish": ids["recipe_dish"]})
    else:
        for f in ("photo_vecs.bin", "photos.json", "recipe_vecs.bin", "recipe_vecs.json", "gallery.json", *CLF_FILES):
            (out / f).unlink(missing_ok=True)

    from .lexicon import PLACES
    meta = {"places": PLACES, "pantry": sorted(config.PANTRY), "textures": config.TEXTURES, "flavors": config.FLAVORS, "aromas": config.AROMAS,
            "intensity": config.INTENSITY, "methods": config.METHODS, "difficulty": config.DIFFICULTY,
            "equipment": analysis.EQUIPMENT, "equip_substitute": {k: sorted(v) for k, v in analysis.EQUIP_SUBSTITUTE.items()},
            "weights": config.WEIGHTS, "from_db": has_recipes, "photos": n_photos, "photos_dropped": n_dropped, "photos_nonfood": n_nonfood, "photos_mislabel": n_mislabel,
            "dishes_with_recipes": sum(1 for v in recipes.values() if v), "recipes": sum(len(v) for v in recipes.values()),
            "dishes_with_nutrition": sum(1 for d in dishes if d["nutrition"]),
            "dishes_with_photo": sum(1 for d in dishes if d["photo"]),
            "visual": {"cap": config.VISUAL_SAME_CATEGORY_CAP, "margin": config.VISUAL_EXCLUDE_MARGIN, "image_mix": config.IMAGE_MIX, "image_w": config.IMAGE_W,
                       "clf": clf_meta}}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return {k: meta[k] for k in ("from_db", "recipes", "dishes_with_recipes", "dishes_with_nutrition", "dishes_with_photo", "photos")}
