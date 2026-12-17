"""檢索與排序：文字、圖片、混合查詢，加上冰箱食材推薦與外觀相似搜尋。

score = w_t·s_text + w_i·s_image + w_g·s_ingredient − w_c·penalty
- 每個分數都先在候選集合內做 min-max 正規化
- s_text  = 0.5 × (查詢 ↔ 食譜文字) + 0.5 × (查詢 ↔ 料理照片)
- s_image = 0.8 × (照片 ↔ 料理照片) + 0.2 × (照片 ↔ 食譜文字)
- s_ingredient = 查詢食材在料理食材中的命中比例（核心食材權重 1，其他 0.5）
- penalty = 未滿足的軟條件比例
沒有建立向量（還沒跑 embedding.build）時，文字分數改用字元二元組相似度，方便離線測試與網站展示。
"""
from __future__ import annotations

import csv
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from . import analysis, config, nlqa
from .db import split
from .lexicon import Lexicon, load, norm


@dataclass
class Dish:
    id: str
    name: str
    category: str
    scope: str
    region: str
    aliases: list[str]
    ingredients: list[str]
    core: set[str]
    methods: list[str] = field(default_factory=list)
    main_method: str | None = None
    minutes: float | None = None
    servings: float | None = None
    difficulty: str | None = None
    tags: dict[str, list[str]] = field(default_factory=dict)
    nutrition: dict | None = None
    seed: list[str] = field(default_factory=list)   # 料理清單裡人工整理的主要食材

    sauces: set[str] = field(default_factory=set)    # 主要食材裡屬於醬料、調味料的（不必備，但會提示）
    n_recipes: int = 0
    ratio: dict[str, float] = field(default_factory=dict)   # 食材出現在幾成食譜裡
    equip_sets: list[list[str]] = field(default_factory=list)   # 每份食譜用到的廚具（沒有食譜就是空的）

    def equip_share(self, e: str) -> float:
        return sum(e in s for s in self.equip_sets) / len(self.equip_sets) if self.equip_sets else 0.0

    def ing_weight(self, i: str) -> float:
        """含某食材的程度：核心食材或名稱裡有 1；其他依出現在幾成食譜（只在一份變化版食譜出現的很低）。"""
        if i in self.core or (len(i) >= 2 and any(i in n for n in [self.name, *self.aliases])):
            return 1.0
        if i not in self.ingredients:
            return 0.0
        return 0.15 + 0.6 * self.ratio.get(i, 0.5)

    def ing_level(self, i: str) -> int:
        """2 確實含有（主要食材、名稱有、或至少三成食譜用到）；1 只有少數食譜用到；0 沒有。"""
        w = self.ing_weight(i)
        if w == 0:
            return 0
        return 2 if w == 1 or self.ratio.get(i, 1.0) >= config.INCLUDE_MIN_RATIO else 1

    def minor_note(self, i: str) -> str:
        n = self.n_recipes
        k = max(1, round(self.ratio.get(i, 0) * n)) if n else 0
        return f"少數食譜用到 {i}（{n} 篇中 {k} 篇）" if n else f"少數食譜用到 {i}"

    @property
    def fridge_core(self) -> set[str]:
        """冰箱推薦用的必備食材：以人工整理的主要食材為準（食譜統計可能漏掉主角或混進雜訊），
        扣掉常備調味料與醬料（醬料另外提示「另備」）。"""
        base = {i for i in (self.seed or self.ingredients) if i not in config.PANTRY}
        return (base - self.sauces) or base


@dataclass
class DishResult:
    id: str
    name: str
    category: str
    scope: str
    region: str
    score: float
    parts: dict[str, float]
    why: list[str]
    warn: list[str]
    main_method: str | None
    minutes: float | None
    difficulty: str | None
    tags: dict[str, list[str]]
    matched_ingredients: list[str]

    def to_dict(self):
        return asdict(self)


@dataclass
class SearchResponse:
    answer: str
    parsed: dict
    relaxed: list[str]
    results: list[DishResult]

    def to_dict(self):
        return {"answer": self.answer, "parsed": self.parsed, "relaxed": self.relaxed,
                "results": [r.to_dict() for r in self.results]}


FILLER = re.compile(r"我想找|我想要|我想|想要|想吃|有沒有|請問|推薦|適合|含有|而且|還有|製作時間|時間|一道|可以|的|吃|找|和|跟|與|或|[，。、,.!?！？\s]")


def clean_residual(s: str) -> str:
    return FILLER.sub("", norm(s))


# 冰箱推薦時「可以沒有」的醬料（甜辣醬、沙茶醬、豆瓣醬、醬油膏…）；糖、油、粉等主要材料仍算必備
SAUCE_PARENTS = {"調味醬", "醬油", "醋"}


def bigrams(s: str) -> set[str]:
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)} | (set(s) if len(s) < 2 else set())


def minmax(x: np.ndarray) -> np.ndarray:
    if x.size == 0:
        return x
    lo, hi = float(x.min()), float(x.max())
    return np.zeros_like(x) if hi - lo < 1e-9 else (x - lo) / (hi - lo)


def guess_methods(name: str) -> list[str]:
    """沒有食譜時，從料理名稱猜做法（只給網站與測試用）。"""
    hints = {"炸": "炸", "酥": "炸", "煎": "煎", "炒": "炒", "蒸": "蒸", "滷": "滷", "燉": "燉", "烤": "烤", "燒": "烤",
             "涼拌": "涼拌", "湯": "煮", "羹": "煮", "粥": "煮", "鍋": "煮", "麵": "煮", "冰": "免開火", "茶": "免開火"}
    out = []
    for k, m in hints.items():
        if k in name and m not in out:
            out.append(m)
    return out


class Engine:
    def __init__(self, con: sqlite3.Connection | None = None, model: str = config.DEFAULT_MODEL,
                 seed_csv: Path | None = None, lexicon: Lexicon | None = None):
        self.lx = lexicon or load()
        self.model = model
        self.dishes: list[Dish] = self._load(con, seed_csv)
        self.by_id = {d.id: d for d in self.dishes}
        self.names: dict[str, str] = {}
        for d in self.dishes:
            for n in [d.name] + d.aliases:
                self.names.setdefault(n, d.id)
        self.vec = self._load_vectors()
        self._encoder = None

    # ---------- 載入 ----------
    def _load(self, con, seed_csv) -> list[Dish]:
        if con is not None and con.execute("SELECT count(*) FROM recipe").fetchone()[0] > 0:
            return self._load_db(con)
        out = []
        with open(seed_csv or config.SEED_DIR / "dishes.csv", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ings = split(r["ingredients"])
                methods = guess_methods(r["name"])
                out.append(Dish(r["id"], r["name"], r["category"], r["scope"], r["region"], split(r["aliases"]),
                                ings, {i for i in ings if i not in config.PANTRY and self.lx.group.get(i) != "調味料"}, methods,
                                analysis.main_method(methods),
                                tags=analysis.auto_tags(r["name"], ings, "", methods), seed=ings,
                                sauces={i for i in ings if self.lx.parent.get(i) in SAUCE_PARENTS}))
        return out

    def _load_db(self, con) -> list[Dish]:
        out = []
        for r in con.execute("SELECT * FROM dish"):
            stats = con.execute("SELECT name, is_core, ratio FROM dish_ingredient_stat WHERE dish_id=? ORDER BY ratio DESC", (r["id"],)).fetchall()
            ings = [s["name"] for s in stats] or split(r["seed_ingredients"])
            core = {s["name"] for s in stats if s["is_core"]} or {
                i for i in split(r["seed_ingredients"]) if i not in config.PANTRY and self.lx.group.get(i) != "調味料"}
            methods = [m[0] for m in con.execute(
                "SELECT method, count(*) c FROM recipe_method JOIN recipe ON recipe.id=recipe_id WHERE dish_id=? GROUP BY method ORDER BY c DESC", (r["id"],))] or guess_methods(r["name"])
            tags: dict[str, list[str]] = {}
            for t in con.execute("SELECT kind, tag FROM dish_tag WHERE dish_id=?", (r["id"],)):
                tags.setdefault(t["kind"], []).append(t["tag"])
            n = con.execute("SELECT * FROM dish_nutrition WHERE dish_id=?", (r["id"],)).fetchone()
            eq: dict[int, list[str]] = {rid: [] for (rid,) in con.execute("SELECT id FROM recipe WHERE dish_id=?", (r["id"],))}
            for rid, e in con.execute("SELECT recipe_id, equipment FROM recipe_equipment JOIN recipe ON recipe.id=recipe_id WHERE dish_id=?", (r["id"],)):
                eq.setdefault(rid, []).append(e)
            out.append(Dish(r["id"], r["name"], r["category"], r["scope"], r["region"], split(r["aliases"]), ings, core,
                            methods, r["main_method"], r["minutes_median"], r["servings_median"], r["difficulty"], tags,
                            dict(n) if n else None, split(r["seed_ingredients"]),
                            {i for i in split(r["seed_ingredients"]) if self.lx.parent.get(i) in SAUCE_PARENTS},
                            con.execute("SELECT count(*) FROM recipe WHERE dish_id=?", (r["id"],)).fetchone()[0],
                            {s["name"]: s["ratio"] or 0.0 for s in stats},
                            [sorted(v, key=analysis.EQUIPMENT.index) for v in eq.values()]))
        return out

    def _load_vectors(self) -> dict | None:
        d = config.EMB_DIR / self.model
        if not (d / "recipe_text.npy").exists():
            return None
        import json
        v = {k: np.load(d / f"{k}.npy") for k in ("recipe_text", "photo")}
        meta = json.loads((d / "ids.json").read_text(encoding="utf-8"))
        v["recipe_dish"] = np.array(meta["recipe_dish"])
        v["photo_dish"] = np.array(meta["photo_dish"])
        return v

    def encoder(self):
        if self._encoder is None:
            from .embedding import Encoder
            self._encoder = Encoder(self.model)
        return self._encoder

    # ---------- 分數 ----------
    def _dish_max(self, sims: np.ndarray, owners: np.ndarray) -> np.ndarray:
        out = np.full(len(self.dishes), -1.0)
        idx = {d.id: i for i, d in enumerate(self.dishes)}
        for s, o in zip(sims, owners):
            i = idx.get(str(o))
            if i is not None and s > out[i]:
                out[i] = s
        out[out < -0.5] = 0
        return out

    def text_scores(self, text: str) -> np.ndarray:
        lexical = self.lexical_scores(text)
        if self.vec is not None and text:
            q = self.encoder().text([text])[0]
            a = self._dish_max(self.vec["recipe_text"] @ q, self.vec["recipe_dish"])
            b = self._dish_max(self.vec["photo"] @ q, self.vec["photo_dish"])
            clip = config.TEXT_MIX[0] * a + config.TEXT_MIX[1] * b
            # 沒爬到食譜的料理沒有向量，所以混一點字詞分數，名稱直接命中的料理也不會被漏掉
            return config.TEXT_CLIP_SHARE * minmax(clip) + (1 - config.TEXT_CLIP_SHARE) * minmax(lexical)
        return lexical

    def lexical_scores(self, text: str) -> np.ndarray:
        qb = bigrams(clean_residual(text))
        if not qb:
            return np.zeros(len(self.dishes))
        out = []
        for d in self.dishes:
            db = bigrams(d.name + "".join(d.aliases) + d.category + "".join(d.ingredients))
            name_hit = 1.0 if any(norm(n) in norm(text) for n in [d.name] + d.aliases) else 0.0
            out.append(0.6 * name_hit + 0.4 * (len(qb & db) / (len(qb) or 1)))
        return np.array(out)

    def image_scores(self, image) -> np.ndarray:
        if self.vec is None:
            raise RuntimeError("還沒有建立向量，請先執行 python -m tsfe run embedding.build")
        q = self.encoder().image([image])[0]
        from . import imgscore
        idx = {d.id: i for i, d in enumerate(self.dishes)}
        pk = np.array([str(o) in idx for o in self.vec["photo_dish"]])
        rk = np.array([str(o) in idx for o in self.vec["recipe_dish"]])
        P = self.vec["photo"][pk]
        pcol = np.array([idx[str(o)] for o in np.asarray(self.vec["photo_dish"])[pk]], dtype=int)
        rcol = np.array([idx[str(o)] for o in np.asarray(self.vec["recipe_dish"])[rk]], dtype=int)
        s = imgscore.scores(q, P, pcol, len(self.dishes), None, self.vec["recipe_text"][rk], rcol)
        return np.where(s > -9, s, 0.0)

    def ingredient_scores(self, groups: list[list[str]]) -> tuple[np.ndarray, list[list[str]]]:
        """每個「含某食材」條件算一次：命中核心食材得 1、非核心得 0.5，取平均。
        所以「含海鮮」的料理不會因為放了三種海鮮就排在只有牡蠣的蚵仔煎前面。"""
        if not groups:
            return np.zeros(len(self.dishes)), [[] for _ in self.dishes]
        scores, hits = [], []
        for d in self.dishes:
            total, got = 0.0, []
            for g in groups:
                gs = set(g)
                h = [i for i in gs if d.ing_weight(i) > 0]
                got += [i for i in h if i not in got]
                total += max((d.ing_weight(i) for i in h), default=0.0)
            scores.append(total / len(groups))
            hits.append(got)
        return np.array(scores, dtype=float), hits

    # ---------- 條件 ----------
    @staticmethod
    def check(d: Dish, c: nlqa.Cond) -> bool | None:
        """True 符合、False 不符合、None 資料不足無法判斷。"""
        k, v = c.kind, c.value
        tags = d.tags or {}
        if k == "scope":
            return d.scope == v
        if k == "category":
            return d.category == v
        if k == "category_any":
            return d.category in v
        if k == "region":
            return v in d.region
        if k == "include":   # 只有少數食譜用到：無法確定（None），結果太少時才補進來、排在後面
            lv = max((d.ing_level(i) for i in v), default=0)
            return True if lv == 2 else None if lv == 1 else False
        if k == "exclude":   # 食材清單之外也看名稱（食譜資料不完整時）；「雞蛋」裡的雞不算
            nm = re.sub(r"雞蛋|蛋", "", d.name)
            if c.text.startswith("素食") and re.search(r"[肉雞鴨鵝豬牛羊魚蝦蟹蚵]", nm):
                return False
            return not any(i in d.ingredients or (len(i) >= 2 and i in nm) for i in v)
        if k == "minutes":
            if d.minutes is None:
                est = sum(analysis.METHOD_MINUTES.get(m, 10) for m in d.methods) + analysis.PREP_PER_INGREDIENT * len(d.ingredients) if d.methods else None
                return None if est is None else est <= v
            return d.minutes <= v
        if k == "servings":
            return None if d.servings is None else abs(d.servings - v) <= 1
        if k == "kcal":
            return None if not d.nutrition else d.nutrition["kcal"] <= v
        if k in ("texture", "flavor", "aroma", "intensity"):
            return v in tags.get(k, [])
        if k.endswith("_not"):
            return v not in tags.get(k[:-4], []) and v not in d.methods
        if k == "method":   # 主要做法，或名稱就寫了（清蒸肉圓、烤玉米、滷肉飯）；只有部分食譜這樣做的不算
            return d.main_method == v or v in d.name
        if k == "veg_main":
            return nlqa.veg_share(d.core, v) >= 0.5
        if k == "name_has":
            return v in d.name
        if k == "difficulty":
            return None if d.difficulty is None else d.difficulty == v
        if k == "dish":
            return d.id == v
        if k in ("equip", "equip_only", "equip_not"):   # 廚具：沒有食譜的料理無法判斷
            if not d.equip_sets:
                return None
            if k == "equip":   # 要用到（任一種）：至少三成食譜用到才算確定，只有少數食譜用到的算資料不足
                share = max(d.equip_share(e) for e in ([v] if isinstance(v, str) else v))
                return True if share >= config.INCLUDE_MIN_RATIO else None if share > 0 else False
            if k == "equip_only":   # 只用這些廚具就做得出來：至少一份食譜需要的廚具都有
                return any(analysis.can_make_with(es, set(v)) for es in d.equip_sets)
            return any(v not in es for es in d.equip_sets)   # 不用某個廚具也有食譜做得出來
        return None

    # ---------- 主入口 ----------
    def search(self, text: str = "", image=None, filters: list[nlqa.Cond] | None = None, top_k: int = 12) -> SearchResponse:
        parsed = nlqa.parse(text, self.lx, self.names) if text else nlqa.Parsed(query="")
        conds = parsed.conds + list(filters or [])
        mode = "hybrid" if text and image is not None else "image" if image is not None else "text"
        w = config.WEIGHTS[mode]
        s_text = minmax(self.text_scores(parsed.residual if parsed.conds else text)) if text else np.zeros(len(self.dishes))
        s_img = minmax(self.image_scores(image)) if image is not None else np.zeros(len(self.dishes))
        raw_ing, hits = self.ingredient_scores([c.value for c in conds if c.kind == "include"])
        s_ing = minmax(raw_ing)
        dish_boost = np.array([1.0 if any(c.kind == "dish" and c.value == d.id for c in conds) else 0.0 for d in self.dishes])

        hard = [c for c in conds if c.hard]
        soft = [c for c in conds if not c.hard]
        relaxed: list[str] = []
        keep = self._apply_hard(hard)
        while keep.sum() < config.RELAX_BELOW and hard:
            dropped = hard.pop()          # 由後往前放寬，最後抽到的條件最先放寬
            relaxed.append(dropped.text)
            soft.append(nlqa.Cond(dropped.kind, dropped.value, False, dropped.text))
            keep = self._apply_hard(hard)

        penalty = np.array([sum(1 for c in soft if self.check(d, c) is False) / (len(soft) or 1) for d in self.dishes])
        soft_ok = np.array([self.soft_grade(d, soft) for d in self.dishes])
        # 同分時：食譜多（較常見）的優先，再來是清單前面的經典小吃
        tie = np.array([0.02 * min(d.n_recipes, 10) / 10 for d in self.dishes]) - 1e-5 * np.arange(len(self.dishes))
        minor = np.array([sum(1 for c in conds if c.kind == "include" and self.check(d, c) is None) for d in self.dishes])
        # 料理名稱就有這個食材或它的同義詞：主角就是它（滷豆乾、炸豆乾），排在只是配料的前面；「海鮮」這類大類不算
        named = np.array([sum(1 for c in conds if c.kind == "include" and len(c.value) <= 3 and any(self._name_has(d, x) for x in c.value)) for d in self.dishes])
        score = w["text"] * s_text + w["image"] * s_img + w["ingredient"] * s_ing - w["penalty"] * penalty + 0.5 * dish_boost + 0.3 * soft_ok + tie \
            - config.MINOR_INCLUDE_PENALTY * minor + 0.15 * named   # 只有少數食譜用到該食材的，排在確實含有的後面
        order = [i for i in np.argsort(-score) if keep[i]][:top_k]
        results = [self._explain(i, score, s_text, s_img, s_ing, penalty, hits[i], hard, soft) for i in order]
        return SearchResponse(self._answer(parsed, conds, results, relaxed), parsed.to_dict(), relaxed, results)

    def _name_has(self, d: Dish, i: str) -> bool:
        if not hasattr(self, "_syn_of"):
            self._syn_of: dict[str, set[str]] = {}
            for w, s in self.lx.alias.items():
                if len(w) >= 2:
                    self._syn_of.setdefault(s, {s}).add(w)
        return any(len(w) >= 2 and w in d.name for w in self._syn_of.get(i, {i}))

    def soft_grade(self, d: Dish, soft: list[nlqa.Cond]) -> float:
        """軟條件符合程度：口感、風味依標籤強弱（第 1 個 1 分、第 2 個 0.7、第 3 個 0.5），其他條件符合就 1 分。"""
        cs = [c for c in soft if c.kind != "dish"]
        if not cs:
            return 0.0
        total = 0.0
        for c in cs:
            if c.kind in ("texture", "flavor", "aroma", "intensity"):
                tags = (d.tags or {}).get(c.kind, [])
                total += [1, 0.7, 0.5][tags.index(c.value)] if c.value in tags[:3] else (0.4 if c.value in tags else 0)
            elif c.kind == "method" and self.check(d, c) is not True:
                total += 0.3 if c.value in d.methods else 0.0   # 只有部分食譜這樣做
            elif c.kind == "veg_main":   # 主要食材是蔬菜、菇、豆製品的比例
                total += nlqa.veg_share(d.core, c.value)
            elif c.kind == "category_any":
                k = c.value.index(d.category) if d.category in c.value else -1
                total += 0.0 if k < 0 else max(0.5, 1 - 0.12 * k)   # 排在前面的分類比較典型
            else:
                total += 1.0 if self.check(d, c) is True else 0.0
        return total / len(cs)

    DATA_KINDS = ("minutes", "servings", "kcal", "difficulty", "include", "equip", "equip_only", "equip_not")

    def _apply_hard(self, hard: list[nlqa.Cond]) -> np.ndarray:
        """時間、份數、熱量、難易度沒有資料的料理：先只留確定符合的；確定符合的太少，才把資料不足的也算進來。"""
        def run(strict: bool) -> np.ndarray:
            keep = np.ones(len(self.dishes), dtype=bool)
            for i, d in enumerate(self.dishes):
                for c in hard:
                    r = self.check(d, c)
                    if r is False or (strict and r is None and c.kind in self.DATA_KINDS):
                        keep[i] = False
                        break
            return keep
        keep = run(True)
        return keep if keep.sum() >= config.RELAX_BELOW else run(False)

    def _explain(self, i, score, s_text, s_img, s_ing, penalty, hit, hard, soft) -> DishResult:
        d = self.dishes[i]
        why, warn = [], []
        strong = [x for x in hit if d.ing_level(x) == 2]
        if strong:
            why.append("含有 " + "、".join(strong))
        why += [d.minor_note(x) for x in hit if d.ing_level(x) == 1 and not strong]
        ok = [c.text for c in hard if self.check(d, c)]
        if ok:
            why.append("符合：" + "、".join(ok))
        soft_ok = [c.text for c in soft if c.kind != "dish" and self.check(d, c) is True]
        if soft_ok:
            why.append("也符合：" + "、".join(soft_ok))
        for c in soft:
            r = self.check(d, c)
            if r is False:
                warn.append(f"不符合軟條件：{c.text}")
            elif r is None and c.kind in ("servings", "minutes", "kcal"):
                warn.append(f"{c.text}：資料不足，無法確認")
        if s_text[i] > 0.6 and not hit:
            why.append("文字描述相符")
        if s_img[i] > 0.6:
            why.append("外觀與照片相似")
        return DishResult(d.id, d.name, d.category, d.scope, d.region, round(float(score[i]), 4),
                          {"text": round(float(s_text[i]), 3), "image": round(float(s_img[i]), 3),
                           "ingredient": round(float(s_ing[i]), 3), "penalty": round(float(penalty[i]), 3)},
                          why, warn, d.main_method, d.minutes, d.difficulty, d.tags, hit)

    @staticmethod
    def _answer(parsed, conds, results, relaxed) -> str:
        if not results:
            return "找不到符合條件的料理，試著減少條件或換個說法。"
        parts = [c.text.replace("範圍：", "").replace("含", "含") for c in conds if c.hard and c.kind != "dish"]
        head = f"找到 {len(results)} 道" + ("符合「" + "、".join(parts) + "」的料理" if parts else "相關料理")
        if relaxed:
            head += "（已放寬：" + "、".join(relaxed) + "）"
        soft = [c.text for c in conds if not c.hard and c.kind != "dish"]
        if soft:
            head += "，" + "、".join(soft) + " 的排在前面"
        return head + "。"

    # ---------- 冰箱食材 ----------
    def fridge(self, have_text: str | list[str], use_pantry: bool = True, max_missing: int = 2,
               use_aromatics: bool = True, equipment: list[str] | None = None) -> dict:
        """equipment：只留用這些廚具做得出來的料理（沒有食譜、無法判斷的保留並標 equip_unknown）。"""
        eq_cond = nlqa.Cond("equip_only", list(equipment), True, "") if equipment else None
        words = have_text if isinstance(have_text, list) else [w for w in norm(have_text).replace(",", "、").split("、") if w]
        have, mapped, unknown = set(), [], []
        for w in words:
            c = self.lx.canon(w)
            if c:
                have.add(c)
                if norm(w) != c:
                    mapped.append(f"{w} → {c}")
            else:
                unknown.append(w)
        if use_pantry:
            have |= config.PANTRY
        skip = config.AROMATICS if use_aromatics else set()   # 辛香料（蒜頭、薑、辣椒）視為已有
        have |= skip
        ready, almost = [], []
        for d in self.dishes:
            core = (d.fridge_core if use_pantry else set(d.seed or d.ingredients)) - skip
            if not core:
                continue
            missing = sorted(core - have)
            got = [i for i in (d.seed or d.ingredients) if i in have and i not in config.PANTRY and i not in skip]
            if not got:
                continue
            eq_ok = self.check(d, eq_cond) if eq_cond else True
            if eq_ok is False:
                continue
            item = {"id": d.id, "name": d.name, "category": d.category, "have": got, "missing": missing,
                    "extra": sorted((d.sauces - config.PANTRY) - have), "coverage": round(len(got) / len(core), 3),
                    "equip_unknown": eq_ok is None}
            if not missing:
                ready.append(item)
            elif len(missing) <= max_missing and len(got) >= 1:
                almost.append(item)
        ready.sort(key=lambda x: (-len(x["have"]), -x["coverage"]))
        almost.sort(key=lambda x: (len(x["missing"]), -x["coverage"]))
        return {"have": sorted(have - config.PANTRY - skip), "mapped": mapped, "unknown": unknown, "ready": ready, "almost": almost}

    # ---------- 外觀相似 ----------
    def visual(self, image, scope: str | None = "台灣小吃", top_k: int = 6) -> dict:
        s = self.image_scores(image)
        order = list(np.argsort(-s))
        first, second = order[0], order[1]
        guess = self.dishes[first]
        exclude_self = s[first] - s[second] >= config.VISUAL_EXCLUDE_MARGIN
        per_cat: dict[str, int] = {}
        out = []
        for i in order:
            d = self.dishes[i]
            if i == first:   # 最可能的料理已經單獨顯示，不再列進相似清單
                continue
            if scope and d.scope != scope:
                continue
            if per_cat.get(d.category, 0) >= config.VISUAL_SAME_CATEGORY_CAP:
                continue
            per_cat[d.category] = per_cat.get(d.category, 0) + 1
            shared = sorted((d.core & guess.core) - config.PANTRY)
            out.append({"id": d.id, "name": d.name, "category": d.category, "score": round(float(s[i]), 4), "shared": shared})
            if len(out) >= top_k:
                break
        return {"guess": {"id": guess.id, "name": guess.name, "score": round(float(s[first]), 4)},
                "excluded_self": bool(exclude_self), "results": out}
