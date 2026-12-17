"""自然語言問題 → 檢索條件。

規則式抽取為主；抽不到東西又有設定 TSFE_LLM_URL 時，才呼叫 LLM 補抽（OpenAI 相容 API）。
每個條件分「硬」「軟」：
- 硬條件：不符合就排除（例：含海鮮、30 分鐘內、不要辣）
- 軟條件：不符合只扣分（例：適合兩個人、最好清淡）
句中出現「最好、希望、盡量、適合、大約、偏」等字時，後面的條件改為軟條件。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field

from . import config
from .lexicon import Lexicon, load, norm

SOFT_MARKERS = ["最好", "希望", "盡量", "儘量", "適合", "大約", "大概", "偏", "想要有點", "可以的話"]
NEG_MARKERS = ["不要", "不含", "不加", "沒有", "不吃", "避開", "除了", "去掉", "不想吃"]
CN = {"一": 1, "兩": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}

CATEGORY_WORDS = {
    "飯": "飯類", "粥": "粥類", "麵": "麵食類", "羹": "羹湯類", "湯": "羹湯類", "火鍋": "鍋物類", "鍋": "鍋物類",
    "炸物": "炸物類", "小菜": "滷味小菜類", "滷味": "滷味小菜類", "熱炒": "台菜熱炒類", "粿": "粿類",
    "甜點": "甜品冰品類", "甜品": "甜品冰品類", "冰品": "甜品冰品類", "糕餅": "糕餅類", "糕點": "糕餅類",
    "飲料": "飲品類", "手搖": "手搖飲類", "早餐": "早餐類", "早午餐": "西式早午餐", "辦桌": "辦桌菜類",
    "國宴": "國宴菜類", "日式": "日式料理", "韓式": "韓式料理", "泰式": "東南亞料理", "越南": "東南亞料理", "川菜": "中式各地料理",
}
# 情境詞：對應到幾個分類（軟條件），排在前面的分類比較典型；第 4 欄是名稱要有的字（例：冰品 → 名稱有「冰」）
# 網站 docs/assets/app.js 的 SCENES 相同
SCENES = [
    (r"夜市", ["炸物類", "煎餅包類", "滷味小菜類", "羹湯類", "手搖飲類"], "夜市小吃", None),
    (r"下午茶", ["糕餅類", "甜品冰品類"], "下午茶", None),
    (r"宵夜|消夜", ["滷味小菜類", "羹湯類", "麵食類", "炸物類", "鍋物類"], "宵夜", None),
    (r"下飯|配飯|配白飯", ["台菜熱炒類", "滷味小菜類"], "下飯菜", None),
    (r"消暑|解暑|清涼|冰品", ["甜品冰品類", "飲品類", "手搖飲類"], "消暑", "冰"),
    (r"點心", ["糕餅類", "粿類", "煎餅包類", "甜品冰品類"], "點心", None),
    (r"飲料|飲品|喝的", ["飲品類", "手搖飲類"], "飲料", None),
    (r"家常菜|家常料理|便當菜|配菜", ["台菜熱炒類", "羹湯類", "滷味小菜類"], "家常菜", None),
]
REGIONS = ["台北", "新北", "基隆", "桃園", "新竹", "台中", "彰化", "南投", "雲林", "嘉義", "台南", "高雄", "屏東",
           "宜蘭", "花蓮", "台東", "澎湖", "金門", "馬祖", "蘭嶼", "客家", "眷村", "原住民", "清真"]
TEXTURE_SYN = {"香脆": "脆", "香酥": "酥", "酥酥": "酥", "酥脆": "脆", "脆脆": "脆", "QQ": "Q彈", "Q": "Q彈", "彈牙": "Q彈", "黏": "黏糯", "糯": "黏糯",
               "嫩": "滑嫩", "綿": "綿密", "嚼勁": "有嚼勁", "爆汁": "多汁", "稠": "濃稠"}
FLAVOR_SYN = {"甜甜": "甜", "鹹鹹": "鹹", "酸酸": "酸", "辣辣": "辣", "麻辣": "辣", "鮮甜": "鮮",
              "重口味": "濃郁", "口味重": "濃郁", "重鹹": "濃郁", "清爽": "清淡", "爽口": "清淡", "不油膩": "清淡", "口味淡": "清淡"}
# 素食加分：主要食材裡蔬菜、菇、豆製品、堅果、水果占多少（蒜、薑、辣椒這類配料不算）
VEG_GROUPS = {"蔬菜", "菇蕈", "豆類與豆製品", "堅果與種子", "水果"}
VEG_EXTRA = {"仙草", "愛玉子", "愛玉"}
VEG_SKIP = {"蒜頭", "蒜", "薑", "辣椒", "香菜", "九層塔", "蔥花"}


def veg_share(core: list[str], veg) -> float:
    core = [i for i in core if i not in VEG_SKIP]
    return sum(i in veg for i in core) / len(core) if core else 0.0


# 素食：排除這些大類與葷料（蛋、奶可以，即台灣常見的蛋奶素）
MEAT_GROUPS = {"豬肉類", "禽肉類", "牛羊肉類", "海鮮水產", "魚漿製品"}
MEAT_EXTRA = {"叉燒", "培根", "火腿", "肉燥", "肉鬆", "臘腸", "貢丸", "香腸", "豬血糕", "餛飩", "豬油", "糯米腸",
              "蠔油", "魚露", "雞高湯", "柴魚", "扁魚", "蝦皮", "蝦米", "干貝"}


# 廚具（名稱和 tsfe/analysis.py 的 EQUIPMENT 相同；網站 docs/assets/app.js 的 EQUIP_WORDS 相同）
# 改寫自 mark82123/tw_street_food_re 的 food/nlq.py：
#   「我有氣炸鍋」「用電鍋做」→ 要用到（equip）；「只有電鍋」→ 只用這些廚具就做得出來（equip_only）；「沒有烤箱」→ 不能用到（equip_not）
EQUIP_WORDS = {"平底鍋／炒鍋": r"平底鍋|炒鍋|不沾鍋|炒菜鍋", "湯鍋": r"湯鍋|燉鍋|鑄鐵鍋|砂鍋", "電鍋": r"電鍋|電子鍋",
               "蒸籠／蒸鍋": r"蒸籠|蒸鍋|蒸爐", "烤箱": r"小?烤箱", "氣炸鍋": r"氣炸鍋|氣炸", "微波爐": r"微波爐|微波",
               "果汁機／調理機": r"果汁機|調理機|料理機", "壓力鍋": r"壓力鍋|快鍋|萬用鍋",
               "攪拌機／打蛋器": r"攪拌機|打蛋器", "專用機器／模具": r"鬆餅機|章魚燒機|雞蛋糕機"}
EQUIP_NEG = r"(?:沒有|沒|不用|不想用|不要用|不使用|不需要用?|不必用?|免用?|無)\s*(?:到|開)?"


def parse_equipment(t: str) -> list[tuple["Cond", tuple[int, int]]]:
    """t 是正規化後的查詢。回傳 [(條件, 在 t 裡的位置)]。"""
    out = []
    only = re.search(r"只有([^,，。；;!！?？]*)", t)
    owned = []
    for eq, pat in EQUIP_WORDS.items():
        m = re.search(pat, t)
        if not m:
            continue
        if re.search(EQUIP_NEG + "(?:" + pat + ")", t):
            out.append((Cond("equip_not", eq, True, f"不用{eq}"), m.span()))
        elif only and only.start(1) <= m.start() < only.end(1):
            owned.append(eq)
            out.append((None, m.span()))
        elif re.search(r"(?:用|有|拿|靠)[^,，。；;]{0,8}?(?:" + pat + ")", t) or \
                re.fullmatch(r"(?:" + pat + r")(?:料理|食譜|做的|可以做的?|能做的?)?(?:什麼|甚麼)?", t.strip(" 。.!！?？")):
            out.append((Cond("equip", eq, True, f"用到{eq}"), m.span()))
    if owned:
        out.append((Cond("equip_only", owned, True, "只用" + "、".join(owned) + "就做得出來"), only.span(1)))
    return out


@dataclass
class Cond:
    kind: str           # scope / category / region / include / exclude / minutes / servings / kcal / texture / flavor / aroma / intensity / method / difficulty / equip / equip_only / equip_not
    value: object
    hard: bool
    text: str           # 給介面顯示的文字

    def to_dict(self):
        return asdict(self)


@dataclass
class Parsed:
    query: str
    conds: list[Cond] = field(default_factory=list)
    ingredients: list[str] = field(default_factory=list)    # 查詢提到的標準食材（含展開）
    residual: str = ""                                        # 拿掉條件後剩下拿去做語意檢索的文字

    def hard(self, kind: str):
        return [c for c in self.conds if c.kind == kind and c.hard]

    def to_dict(self):
        return {"query": self.query, "conds": [c.to_dict() for c in self.conds],
                "ingredients": self.ingredients, "residual": self.residual}


def _num(s: str) -> float | None:
    s = norm(s)
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    if s and all(ch in CN for ch in s):
        if "十" in s:
            a, _, b = s.partition("十")
            return (CN.get(a, 1) if a else 1) * 10 + (CN.get(b, 0) if b else 0)
        return float(CN[s[0]])
    return None


def _soft_before(text: str, pos: int, window: int = 8) -> bool:
    seg = text[max(0, pos - window):pos]
    return any(m in seg for m in SOFT_MARKERS)


NEG_RE = re.compile("(" + "|".join(NEG_MARKERS) + r")(吃|加|放|有|含)?[ ,、]?$")
STOP_WORDS = ["冰箱", "料理", "一道", "一些", "什麼", "推薦", "可以做", "可以煮"]


def _neg_before(text: str, pos: int) -> bool:
    return bool(NEG_RE.search(text[max(0, pos - 5):pos]))


def parse(query: str, lx: Lexicon | None = None, dish_names: dict[str, str] | None = None) -> Parsed:
    """dish_names：{名稱或別名: 料理編號}，查詢直接提到料理時會變成「dish」軟條件。"""
    lx = lx or load()
    t = norm(query)
    p = Parsed(query=query)
    used: list[tuple[int, int]] = []
    for w in STOP_WORDS:
        for m in re.finditer(w, t):
            used.append(m.span())
    for name in sorted(dish_names or {}, key=len, reverse=True):
        i = t.find(norm(name))
        if len(name) >= 2 and i >= 0 and not any(s <= i < e for s, e in used):
            p.conds.append(Cond("dish", dish_names[name], False, f"料理：{name}"))
            used.append((i, i + len(norm(name))))
    # 廚具：要比做法、分類早（「氣炸鍋」不是「炸」也不是鍋物）
    for c, span in parse_equipment(t):
        if c is not None:
            p.conds.append(c)
        used.append(span)
    # 鄉鎮地名（鹽水、關廟…）：當成所屬縣市的地區條件，不拆成食材（「鹽水」不是鹽和水）
    from .lexicon import PLACES, is_place_at
    for place in sorted(PLACES, key=len, reverse=True):
        for m in re.finditer(place, t):
            # 地名是食材名稱的一部分時（關廟麵是一種麵條）以食材為準
            in_ing = any(a in t and t.find(a) <= m.start() < t.find(a) + len(a) for a in lx.alias if place in a and len(a) > len(place))
            if not any(s <= m.start() < e for s, e in used) and is_place_at(t, m.start(), m.end()) and not in_ing:
                county = PLACES[place]
                if county not in [c.value for c in p.conds if c.kind == "region"]:
                    p.conds.append(Cond("region", county, not _soft_before(t, m.start()), f"地區：{county}（{place}）"))
                used.append(m.span())
    # 食材大類（要比風味早，避免「海鮮」被當成「鮮」）
    for word in ["海鮮", "海產", "水產", "肉類"]:
        i = t.find(word)
        if i >= 0:
            neg = _neg_before(t, i)
            names = sorted(lx.expand(word))
            p.conds.append(Cond("exclude" if neg else "include", names, True, ("不含" if neg else "含") + word))
            used.append((i, i + len(word)))
            if not neg:
                p.ingredients += names

    def add(kind, value, hard, text, span):
        p.conds.append(Cond(kind, value, hard, text))
        used.append(span)

    # 範圍
    if re.search(r"台灣(料理|小吃|味|菜)", t):
        m = re.search(r"台灣(料理|小吃|味|菜)", t)
        add("scope", "台灣小吃", not _soft_before(t, m.start()), "範圍：台灣小吃", m.span())
    # 時間
    for m in re.finditer(r"(\d+|[一二兩三四五六七八九十半]+)\s*(個)?\s*(分鐘|小時)\s*(內|以內|之內)?|(?:不超過|少於|低於|在)\s*(\d+|[一二兩三四五六七八九十半]+)\s*(分鐘|小時)", t):
        n = _num(m.group(1) or m.group(5) or "")
        unit = m.group(3) or m.group(6)
        if n is None:
            continue
        mins = n * 60 if unit == "小時" else n
        add("minutes", mins, not _soft_before(t, m.start()), f"製作時間 ≤ {mins:g} 分鐘", m.span())
    if "快速" in t or "簡單快" in t:
        i = t.index("快速") if "快速" in t else t.index("簡單快")
        add("minutes", 30, False, "製作時間 ≤ 30 分鐘", (i, i + 2))
    # 份數
    m = re.search(r"(\d+|[一二兩三四五六七八九十])\s*(個人|人份|人吃|位|人)", t)
    if m:
        n = _num(m.group(1))
        # 份數一律當軟條件：多數食譜沒寫份數，而且份量本來就能調整
        add("servings", n, False, f"約 {n:g} 人份", m.span())
    # 熱量
    m = re.search(r"(\d+)\s*(大卡|卡|kcal)\s*(以下|以內|內)?", t, re.I)
    if m:
        add("kcal", float(m.group(1)), not _soft_before(t, m.start()), f"每人份 ≤ {m.group(1)} kcal", m.span())
    if re.search(r"低卡|低熱量|減肥|減脂", t):
        add("kcal", 500.0, False, "每人份 ≤ 500 kcal", (0, 0))
    # 素食（蛋奶素）：排除肉、海鮮與葷料
    m = re.search(r"素食|吃素|素的|蔬食|全素|蛋奶素|素料理", t)
    if m:
        meat = sorted({n for n, g in lx.group.items() if g in MEAT_GROUPS} | MEAT_EXTRA)
        add("exclude", meat, True, "素食（不含肉、海鮮）", m.span())
        veg = sorted({n for n, g in lx.group.items() if g in VEG_GROUPS} | VEG_EXTRA)
        p.conds.append(Cond("veg_main", veg, False, "以蔬菜、豆製品為主"))
    # 青菜、蔬菜：主要食材是蔬菜的排前面（炒高麗菜、燙地瓜葉）
    m = re.search(r"青菜|蔬菜|時蔬|葉菜", t)
    if m and not any(c.kind == "veg_main" for c in p.conds):
        # 青菜、葉菜：葉菜與芽菜；蔬菜、時蔬：再加瓜果（玉米、冬瓜除外）與菇；都不含根莖與辛香料
        greens = m.group() in ("青菜", "葉菜")
        veg = sorted(n for n, g in lx.group.items() if lx.parent.get(n) in ("葉菜", "芽菜")
                     or (not greens and (g == "菇蕈" or (lx.parent.get(n) == "瓜果" and n not in ("玉米", "冬瓜")))))
        add("veg_main", veg, False, "以蔬菜為主", m.span())
    # 情境詞（夜市、下午茶、宵夜、下飯、消暑、點心）
    for pat, cats, label, name_has in SCENES:
        m = re.search(pat, t)
        if not m or any(s <= m.start() < e for s, e in used):
            continue
        # 炸物點心（已講分類）、甜甜的點心（交給甜點規則）不套用「點心」情境
        if label == "點心" and (any(len(w) > 1 and w in t for w in CATEGORY_WORDS) or re.search(r"甜|糕餅|餅乾|餅干", t)):
            continue
        add("category_any", cats, False, f"情境：{label}", m.span())
        used.extend(x.span() for x in re.finditer(pat, t))   # 同一情境的其他關鍵詞（消暑的「冰品」）也不再拆成食材或分類
        if name_has:
            p.conds.append(Cond("name_has", name_has, False, f"名稱有「{name_has}」"))
    # 分類、地區
    for w, cat in CATEGORY_WORDS.items():
        i = t.find(w)
        if any(c.kind == "category_any" and cat in c.value for c in p.conds):
            continue   # 已經在情境裡（下午茶甜點的「甜點」）
        if i >= 0 and not any(s <= i < e for s, e in used) and cat not in [c.value for c in p.conds if c.kind == "category"]:
            if w in ("湯", "麵", "飯") and (lx.canon(t[i:i + 2]) is not None
                                          or any(a in t and t.find(a) <= i < t.find(a) + len(a) for a in lx.alias if len(a) >= 2 and w in a)):
                continue   # 「麵」是食材名稱的一部分（關廟麵、意麵），不當成分類
            # 分類詞在句尾就是要找的東西（「清淡的湯」「藥膳鍋」），當硬條件；其他位置是修飾，當軟條件
            at_end = w in ("湯", "羹", "麵", "飯", "粥") and i + len(w) == len(re.sub(r"[。！？!?.\s]+$", "", t))
            add("category", cat, at_end and not _soft_before(t, i), f"分類：{cat}", (i, i + len(w)))
    for r in REGIONS:
        i = t.find(r)
        if i >= 0 and not any(s <= i < e for s, e in used) and r not in [c.value for c in p.conds if c.kind == "region"]:
            add("region", r, not _soft_before(t, i), f"地區：{r}", (i, i + len(r)))
    # 製作方式、難易度
    for mth in config.METHODS:
        for m in re.finditer(re.escape(mth) + r"(的|物)?", t):
            if any(s <= m.start() < e for s, e in used):
                continue
            neg = _neg_before(t, m.start())
            add("method", mth, True if neg else not _soft_before(t, m.start()) and "炸物" not in t,
                ("不要" if neg else "") + f"做法：{mth}", m.span())
            if neg:
                p.conds[-1].kind = "method_not"
            break
    for d in config.DIFFICULTY:
        i = t.find(d)
        if i >= 0:
            add("difficulty", d, False, f"難易度：{d}", (i, i + len(d)))
    if "新手" in t:
        add("difficulty", "簡單", False, "難易度：簡單", (t.find("新手"), t.find("新手") + 2))
    # 口感、風味
    for word, tag in sorted(list(TEXTURE_SYN.items()) + [(x, x) for x in config.TEXTURES], key=lambda x: -len(x[0])):
        i = t.find(word)
        if i >= 0 and tag not in [c.value for c in p.conds if c.kind == "texture"] and not any(s <= i < e for s, e in used):
            add("texture", tag, False, f"口感：{tag}", (i, i + len(word)))
    if "麻辣" in t and not any(c.kind == "flavor" and c.value == "麻" for c in p.conds):
        p.conds.append(Cond("flavor", "麻", False, "風味：麻"))
    for word, tag in sorted(list(FLAVOR_SYN.items()) + [(x, x) for x in config.FLAVORS + config.INTENSITY + config.AROMAS], key=lambda x: -len(x[0])):
        i = t.find(word)
        if i < 0 or any(s <= i < e for s, e in used):
            continue
        kind = "intensity" if tag in config.INTENSITY else "aroma" if tag in config.AROMAS else "flavor"
        if tag in [c.value for c in p.conds if c.kind in (kind, kind + "_not")]:
            continue
        neg = _neg_before(t, i)
        add(kind + ("_not" if neg else ""), tag, neg, ("不要" + tag) if neg else (("風味：" if kind != "intensity" else "") + tag), (i, i + len(word)))
    # 「米製、米做的、米食」：所有米（白米、糯米、在來米…），不是只有白米
    m = re.search(r"米製|米做|米食|米類", t)
    if m and not any(s <= m.start() < e for s, e in used):
        add("include", sorted({"米"} | lx.children.get("米", set())), False, "含 米（各種米）", m.span())
    # 食材
    masked = list(t)
    for s, e in used:
        for k in range(s, min(e, len(masked))):
            masked[k] = " "
    masked_t = "".join(masked)
    for name in lx.find_in_text(masked_t):
        alias_pos = min((masked_t.find(a) for a, c in lx.alias.items() if c == name and a in masked_t), default=-1)
        if alias_pos < 0:
            continue
        neg = _neg_before(masked_t, alias_pos)
        names = sorted({name} | lx.children.get(name, set()))
        add("exclude" if neg else "include", names, not _soft_before(masked_t, alias_pos),
            ("不含 " if neg else "含 ") + name, (alias_pos, alias_pos + len(name)))
        if not neg:
            p.ingredients += names
    # 想吃甜的、點心、餅乾，又沒提到正餐（飯、麵、肉…）時，偏向甜點與糕餅；「甜湯」偏向甜品
    sweet_snack = ["甜點", "點心", "零食", "下午茶", "甜食", "糕點", "小點"]
    biscuit = re.search(r"餅乾|餅干", t)
    wants_sweet = any(c.kind == "flavor" and c.value == "甜" for c in p.conds) or any(w in t for w in sweet_snack) or biscuit
    savory = re.search(r"飯|麵|粥|羹|肉|鍋|菜|海鮮|雞|豬|牛|魚|蝦", re.sub(r"菜脯|甜不辣", "", t))
    # 已經明講了別的分類（「炸物點心」的炸物）：「點心」只是泛稱，不改成甜點，也不另外算成糕餅類
    other_cat = any(c.kind == "category" and c.value not in ("糕餅類", "甜品冰品類") for c in p.conds)
    if other_cat and "點心" in t and "糕餅" not in t:
        p.conds = [c for c in p.conds if not (c.kind == "category" and c.value == "糕餅類" and not c.hard)]
    if wants_sweet and not savory and not other_cat and not any(c.kind in ("include", "dish", "category_any") for c in p.conds):
        pref = ["糕餅類"] if biscuit else ["甜品冰品類"] if "湯" in t else ["糕餅類", "甜品冰品類"]
        p.conds = [c for c in p.conds if not (c.kind == "category" and not c.hard)]
        text = "偏甜點、糕餅" if len(pref) > 1 else ("偏糕餅、餅乾" if pref[0] == "糕餅類" else "偏甜湯、甜品")
        p.conds.append(Cond("category_any", pref, False, text))
    # 剩下的文字給語意檢索
    rest = list(t)
    for s, e in used:
        for k in range(s, min(e, len(rest))):
            rest[k] = " "
    p.residual = re.sub(r"\s+", " ", "".join(rest)).strip() or t
    p.ingredients = sorted(set(p.ingredients))
    if not p.conds and os.environ.get("TSFE_LLM_URL"):
        p = llm_fallback(query, p)
    return p


def llm_fallback(query: str, p: Parsed) -> Parsed:
    """規則抽不到條件時，請 LLM 以 JSON 回傳條件。失敗就維持原樣。"""
    try:
        import requests
        prompt = ("把下面的料理查詢拆成 JSON：{\"include\":[],\"exclude\":[],\"minutes\":null,\"servings\":null,"
                  "\"texture\":[],\"flavor\":[],\"method\":[]}。只輸出 JSON。\n查詢：" + query)
        r = requests.post(os.environ["TSFE_LLM_URL"], timeout=20, headers={"Authorization": "Bearer " + os.environ.get("TSFE_LLM_KEY", "")},
                          json={"model": os.environ.get("TSFE_LLM_MODEL", "gpt-4o-mini"), "messages": [{"role": "user", "content": prompt}]})
        data = json.loads(r.json()["choices"][0]["message"]["content"])
    except Exception:
        return p
    for k in ("include", "exclude"):
        for w in data.get(k) or []:
            p.conds.append(Cond(k, [w], True, ("含 " if k == "include" else "不含 ") + w))
    if data.get("minutes"):
        p.conds.append(Cond("minutes", float(data["minutes"]), True, f"製作時間 ≤ {data['minutes']} 分鐘"))
    if data.get("servings"):
        p.conds.append(Cond("servings", float(data["servings"]), False, f"約 {data['servings']} 人份"))
    for k in ("texture", "flavor", "method"):
        for w in data.get(k) or []:
            p.conds.append(Cond(k, w, False, w))
    return p
