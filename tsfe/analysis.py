"""食譜步驟與料理特徵的規則式分析（不需要模型，可單元測試）。

- 步驟：火候、器具、時間
- 食譜：製作方式（12 種）、總時間估計、份數
- 料理：難易度、口感、風味、香氣、清淡／濃郁
規則先自動標註，再由人工確認（dish_tag.source = manual）。
"""
from __future__ import annotations

import re

from . import config
from .lexicon import norm

HEAT = ["大火", "中大火", "中火", "中小火", "小火", "微火"]
TOOLS = ["平底鍋", "炒鍋", "湯鍋", "電鍋", "蒸籠", "烤箱", "氣炸鍋", "微波爐", "壓力鍋", "砂鍋", "鑄鐵鍋", "果汁機", "調理機"]
METHOD_WORDS = {
    "氣炸": ["氣炸"],
    "炸": ["油炸", "下鍋炸", "炸至", "炸到", "酥炸", "炸熟", "回炸", "入鍋炸"],
    "煎": ["煎", "乾煎"],
    "炒": ["炒", "爆香", "拌炒", "快炒"],
    "蒸": ["蒸", "電鍋"],
    "煮": ["煮", "熬", "滾"],
    "燙": ["汆燙", "燙", "川燙"],
    "滷": ["滷"],
    "燉": ["燉", "燜", "煨"],
    "烤": ["烤", "炙燒", "烘"],
    "涼拌": ["涼拌", "拌勻", "冰鎮"],
}
NO_COOK_HINT = ["不需開火", "免開火", "直接拌", "冷藏即可"]

DUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:~|～|-|到)?\s*(\d+(?:\.\d+)?)?\s*(小時|分鐘|分|秒)")


def norm_steps(steps: list[str]) -> list[str]:
    return [re.sub(r"^\s*(\d+[.、)]|步驟\s*\d+[:：]?)\s*", "", s).strip() for s in steps if s.strip()]


def step_meta(text: str) -> dict:
    t = norm(text)
    heat = next((h for h in HEAT if h in t), None)
    tool = next((x for x in TOOLS if x in t), None)
    minutes = 0.0
    for a, b, unit in DUR_RE.findall(t):
        v = (float(a) + float(b)) / 2 if b else float(a)
        minutes += v * 60 if unit == "小時" else v / 60 if unit == "秒" else v
    return {"heat": heat, "tool": tool, "minutes": minutes or None}


# 步驟裡的動作（依烹調流程大致排序）；用來產生「做法摘要」，不需要轉載步驟原文
ACTIONS = ["洗", "泡", "切", "剁", "拍", "刨", "醃", "揉", "擀", "包", "爆香", "炒", "煎", "炸", "氣炸", "烤", "蒸", "燙", "煮", "燉", "滷",
           "燜", "調味", "勾芡", "拌", "淋", "撒", "放涼", "冷藏", "盛盤"]
ACTION_SYN = {"汆燙": "燙", "川燙": "燙", "水煮": "煮", "煮滾": "煮", "熬": "煮", "攪拌": "拌", "拌勻": "拌", "醃漬": "醃", "醃製": "醃",
              "切絲": "切", "切片": "切", "切丁": "切", "切塊": "切", "切段": "切", "剝": "切", "泡軟": "泡", "浸泡": "泡", "裝盤": "盛盤",
              "起鍋": "盛盤", "上桌": "盛盤", "冰鎮": "冷藏", "放入冰箱": "冷藏", "太白粉水": "勾芡", "炸至": "炸", "油炸": "炸", "炒香": "炒",
              "拌炒": "炒", "翻炒": "炒", "煎至": "煎", "電鍋": "蒸", "盛碗": "盛盤", "盛入": "盛盤", "加鹽": "調味", "調味料": "調味",
              "去皮": "切"}


def step_digest(text: str, lx) -> dict:
    """一個步驟 → {actions, items, heat, tool, minutes}。只取出結構化資訊，不保留原文。"""
    t = norm(text)
    acts = []
    rest = t
    for w, a in sorted(ACTION_SYN.items(), key=lambda kv: -len(kv[0])):
        if w in rest:
            if a not in acts:
                acts.append(a)
            rest = rest.replace(w, " ")      # 「拌炒」算炒，不要再多算一個「拌」
    for a in sorted(ACTIONS, key=len, reverse=True):
        if a in rest and a not in acts:
            acts.append(a)
            rest = rest.replace(a, " ")
    acts.sort(key=lambda a: ACTIONS.index(a) if a in ACTIONS else 99)
    items = [x for x in lx.find_in_text(t) if x not in ("水",)][:6]
    return {"actions": acts[:4], "items": items, **step_meta(text)}


def methods_of(steps: list[str]) -> list[str]:
    text = norm(" ".join(steps))
    found = []
    for m, words in METHOD_WORDS.items():
        if any(w in text for w in words):
            if m == "炸" and "氣炸" in found and not any(w in text.replace("氣炸", "") for w in words):
                continue
            found.append(m)
    # 「拌勻」「冰鎮」在熱菜裡也很常見（拌勻醬汁、拌飯），只有整份食譜沒有加熱做法、或明寫「涼拌」時才算涼拌
    HEAT = ("炸", "氣炸", "煎", "炒", "蒸", "煮", "燙", "滷", "燉", "烤")
    if "涼拌" in found and "涼拌" not in text and any(m in found for m in HEAT):
        found.remove("涼拌")
    if not found or any(h in text for h in NO_COOK_HINT):
        if not any(m in found for m in ("炸", "氣炸", "煎", "炒", "蒸", "煮", "燙", "滷", "燉", "烤")):
            found = [m for m in found if m == "涼拌"] + ["免開火"]
    return found


def main_method(methods: list[str]) -> str | None:
    """主要做法：依「最能代表成品樣貌」的優先順序挑一個。"""
    order = ["炸", "氣炸", "烤", "滷", "燉", "蒸", "煎", "炒", "燙", "煮", "涼拌", "免開火"]
    return next((m for m in order if m in methods), None)


# ---------------- 廚具 ----------------
# 規則改寫自 mark82123/tw_street_food_re 的 food/preprocess.py（derive_equipment）：
# 先看標題與步驟有沒有明講，沒講的再由做法推（煎炒炸 → 平底鍋／炒鍋；滷、煮湯、汆燙 → 湯鍋；蒸 → 蒸籠／蒸鍋；烤 → 烤箱）。
# 推出來的是「至少需要」的廚具，步驟寫得很簡略的食譜可能漏掉。網站 docs/assets/app.js 的 EQUIP_WORDS 對應這裡的名稱。
EQUIPMENT = ["平底鍋／炒鍋", "湯鍋", "電鍋", "蒸籠／蒸鍋", "烤箱", "氣炸鍋", "微波爐", "果汁機／調理機", "壓力鍋",
             "攪拌機／打蛋器", "專用機器／模具"]
EQUIP_PAT = [
    ("電鍋", r"電鍋|電子鍋|外鍋"), ("烤箱", r"烤箱|上火|下火|上下火|預熱\s*\d+\s*度"), ("氣炸鍋", r"氣炸"), ("微波爐", r"微波"),
    ("果汁機／調理機", r"果汁機|調理機|料理機|食物處理機|攪拌棒|均質機"), ("壓力鍋", r"壓力鍋|快鍋|萬用鍋"),
    ("蒸籠／蒸鍋", r"蒸籠|蒸鍋|蒸爐|水波爐|蒸架"), ("平底鍋／炒鍋", r"平底鍋|炒鍋|不沾鍋|鍋鏟|鐵鍋"),
    ("湯鍋", r"湯鍋|燉鍋|鑄鐵鍋|砂鍋|深鍋"), ("攪拌機／打蛋器", r"攪拌機|打蛋器|麵包機"),
    ("專用機器／模具", r"鬆餅機|雞蛋糕[機模]|章魚燒[烤機]|車輪餅[機模]|製麵機|刨冰機|烤盤機"),
]
_PAN = r"煎|炒|油炸|酥炸|炸至|炸到|下鍋炸|炸熟|回炸|油溫|熱鍋|起油鍋|爆香"
_POT = r"煮滾|煮熟|水煮|煮至|煮到|煮開|煮軟|熬|滷|燉|汆燙|川燙|燙熟|滾水|水滾|煮\s*\d+\s*分"
_STOVE = r"滾水|水滾|汆燙|川燙|燙熟|煮滾|煮開"
# 「我只有這些廚具」時可以互相代替的：電鍋可以蒸、壓力鍋可以煮湯
EQUIP_SUBSTITUTE = {"蒸籠／蒸鍋": {"電鍋"}, "湯鍋": {"壓力鍋"}}


def equipment_of(title: str, steps: list[str], methods: list[str] | None = None) -> list[str]:
    text = norm((title or "") + " " + " ".join(steps))
    methods = methods if methods is not None else methods_of(steps)
    eq = {name for name, pat in EQUIP_PAT if re.search(pat, text)}
    if re.search(_PAN, text.replace("氣炸", "")):
        eq.add("平底鍋／炒鍋")
    if not eq & {"壓力鍋", "湯鍋"} and re.search(_STOVE if "電鍋" in eq else _POT, text):
        eq.add("湯鍋")
    if "蒸" in text.replace("蒸發", "") and not eq & {"電鍋", "蒸籠／蒸鍋"}:
        eq.add("蒸籠／蒸鍋")
    if "烤" in methods and not eq & {"烤箱", "氣炸鍋"}:
        eq.add("烤箱")
    return [e for e in EQUIPMENT if e in eq]


def can_make_with(needed: set[str] | list[str], owned: set[str]) -> bool:
    """食譜需要的廚具都在 owned 裡（可用 EQUIP_SUBSTITUTE 代替）。"""
    return all(e in owned or (EQUIP_SUBSTITUTE.get(e, set()) & owned) for e in needed)


def parse_iso_duration(s: str) -> float | None:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?", (s or "").strip())
    if not m or not any(m.groups()):
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def parse_servings(s: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:~|-|～)?\s*(\d+(?:\.\d+)?)?", norm(s or ""))
    if not m:
        return None
    a, b = float(m.group(1)), m.group(2)
    return (a + float(b)) / 2 if b else a


# 沒標時間時的估計（分鐘，初始值）
METHOD_MINUTES = {"炸": 15, "氣炸": 15, "煎": 10, "炒": 8, "蒸": 25, "煮": 15, "燙": 5, "滷": 60, "燉": 90, "烤": 25, "涼拌": 5, "免開火": 5}
PREP_PER_INGREDIENT = 2


def estimate_minutes(steps: list[str], methods: list[str], n_ingredients: int) -> float:
    explicit = sum(step_meta(s)["minutes"] or 0 for s in steps)
    if explicit:
        return explicit + PREP_PER_INGREDIENT * n_ingredients
    return sum(METHOD_MINUTES.get(m, 10) for m in methods) + PREP_PER_INGREDIENT * n_ingredients


def difficulty(minutes: float | None, n_steps: int, n_ingredients: int, methods: list[str]) -> str:
    """點數制：時間、步驟數、食材數、費工做法各加分。"""
    pts = 0
    m = minutes or 0
    pts += 0 if m <= 30 else 1 if m <= 90 else 2
    pts += 0 if n_steps <= 6 else 1 if n_steps <= 12 else 2
    pts += 0 if n_ingredients <= 8 else 1
    pts += 1 if any(x in methods for x in ("炸", "滷", "燉")) else 0
    return "簡單" if pts <= 1 else "中等" if pts <= 3 else "費工"


# ---------------- 口感、風味 ----------------
TEXTURE_RULES = {
    "脆": ["酥脆", "脆", "爽脆"],
    "酥": ["酥", "千層", "起酥"],
    "軟": ["軟", "鬆軟", "綿軟"],
    "滑嫩": ["滑嫩", "嫩", "滑順", "豆腐", "蒸蛋"],
    "Q彈": ["Q彈", "Q", "彈牙", "地瓜粉", "粉圓", "珍珠", "波霸", "芋圓", "貢丸", "魚漿"],
    "黏糯": ["糯米", "麻糬", "黏", "糯"],
    "綿密": ["綿密", "芋泥", "紅豆沙", "綠豆沙"],
    "有嚼勁": ["嚼勁", "筋道", "牛腱", "魷魚", "麵條"],
    "多汁": ["多汁", "爆汁", "湯汁", "皮凍"],
    "濃稠": ["勾芡", "羹", "濃稠", "太白粉水"],
}
FLAVOR_RULES = {
    "甜": ["糖", "蜂蜜", "煉乳", "麥芽", "甜"],
    "鹹": ["醬油", "鹽", "鹹"],
    "酸": ["醋", "檸檬", "酸菜", "酸"],
    "辣": ["辣椒", "辣油", "豆瓣醬", "咖哩", "辣"],
    "苦": ["苦瓜", "苦茶", "苦"],
    "麻": ["花椒", "麻辣"],
    "鮮": ["蝦", "蛤蜊", "牡蠣", "干貝", "柴魚", "魚", "高湯", "花枝", "小卷"],
}
AROMA_RULES = {
    "蒜香": ["蒜頭", "蒜泥", "蒜酥"], "蔥香": ["蔥", "紅蔥頭", "油蔥酥"], "麻油香": ["麻油"],
    "九層塔香": ["九層塔"], "酒香": ["米酒", "紹興", "酒釀", "高粱"], "藥膳": ["當歸", "枸杞", "紅棗", "人蔘", "四神"],
    "滷香": ["八角", "滷"], "沙茶": ["沙茶"], "咖哩": ["咖哩"], "炭烤香": ["炭烤", "烤"],
    "奶香": ["奶油", "牛奶", "起司", "鮮奶"], "茶香": ["紅茶", "綠茶", "烏龍", "四季春", "茶"], "發酵": ["泡菜", "臭豆腐", "腐乳", "味噌", "豆豉", "紅糟"],
}
RICH_HINT = ["炸", "滷", "燉", "爌", "豬油", "奶油", "勾芡", "麻辣"]
LIGHT_HINT = ["清蒸", "清燉", "汆燙", "涼拌", "清湯", "白斬"]
HEAVY_SOUP = ["太白粉", "地瓜粉", "勾芡", "麻油", "沙茶", "咖哩", "辣油", "豬油", "奶油", "麻辣", "藥燉", "當歸", "中藥"]


# 配料或材料名稱裡的「酥」「脆」不代表整道菜的口感（紅蔥酥、蒜酥、蛋酥、酥油…）
GARNISH_WORDS = re.compile(r"(油蔥酥|紅蔥酥|蒜酥|蔥酥|蛋酥|魚酥|花生酥|酥油|起酥油|麵包粉|脆瓜|脆梅)")
CRISPY = {"脆", "酥"}
CRISPY_METHODS = {"炸", "氣炸", "烤"}
SOUPY = re.compile(r"(湯|羹|粥|鍋|爐|米粉|冬粉|麵線|飲|茶|汁|冰)")   # 湯品、粥、鍋物、飲料：不標「脆」「酥」


CRISPY_CATEGORIES = {"糕餅類", "炸物類"}   # 花生糖、米香、方塊酥這類不一定是炸或烤，但本來就可能脆


def auto_tags(name: str, ingredients: list[str], steps_text: str, methods: list[str], main: str | None = None,
              category: str | None = None, region: str | None = None) -> dict[str, list[str]]:
    """規則式標註。名稱裡出現的詞權重最高；步驟和食材的詞要出現至少 2 次才算。
    「脆」「酥」只給炸、烤的料理，或名稱本身就有這個字的料理。"""
    ing = norm(" ".join(ingredients))
    steps = norm(steps_text)
    from .lexicon import strip_place
    nm = strip_place(norm(name), region)   # 名稱開頭的地名（鹽水意麵的鹽水）不算口感風味線索
    # 主要做法：有傳就用（資料管線依各食譜出現次數決定），否則從做法清單推
    main = main or main_method(methods)
    if nm.startswith("炸") and "炸醬" not in nm:
        main = "炸"

    def pick(rules: dict[str, list[str]], limit: int, texture: bool = False) -> list[str]:
        scored = []
        i_txt, s_txt = (GARNISH_WORDS.sub("", ing), GARNISH_WORDS.sub("", steps)) if texture else (ing, steps)
        for tag, ws in rules.items():
            in_name = any(w in nm for w in ws)
            # 名稱命中 3 分、主要食材每次 2 分、步驟每次 1 分；合計 ≥2 才標
            s = 3 * in_name + sum(2 * i_txt.count(w) + s_txt.count(w) for w in ws)
            if tag in CRISPY and not in_name and category not in CRISPY_CATEGORIES and (main not in CRISPY_METHODS or SOUPY.search(nm)):
                s = 0
            if s >= 2 or in_name:
                scored.append((s, tag))
        return [t for s, t in sorted(scored, key=lambda x: -x[0])][:limit]

    blob_all = nm + " " + ing + " " + steps + " " + " ".join(methods)
    rich = sum(blob_all.count(w) for w in RICH_HINT)
    light = sum(blob_all.count(w) for w in LIGHT_HINT)
    # 清湯：羹湯類、名稱不是「羹」、食材沒有勾芡或重口味的東西（蛤蜊湯、竹筍湯、貢丸湯）
    if category == "羹湯類" and "羹" not in nm and not any(w in ing for w in HEAVY_SOUP):
        light += 2
    intensity = ["濃郁"] if rich > light else ["清淡"] if light > rich else []
    return {"texture": pick(TEXTURE_RULES, 3, texture=True), "flavor": pick(FLAVOR_RULES, 3),
            "aroma": pick(AROMA_RULES, 2), "intensity": intensity}


assert set(TEXTURE_RULES) == set(config.TEXTURES)
assert set(FLAVOR_RULES) == set(config.FLAVORS)
assert set(AROMA_RULES) == set(config.AROMAS)


# ---- 食譜標題與料理是否相關 ----
# 食譜網站的搜尋常回傳只沾到一兩個字的食譜（例：搜「豬油拌飯」得到「麻油豬湯飯」），
# 這些食譜會把錯的食材、風味、營養、照片帶進料理，所以只保留標題對得上的。
_TITLE_VARIANTS = str.maketrans({"蕃": "番", "蠣": "蜊", "猪": "豬", "臺": "台", "麪": "麵", "魯": "滷"})
TITLE_BIGRAM_MIN = 0.6


def _norm_title(s: str) -> str:
    return re.sub(r"\s+", "", s or "").translate(_TITLE_VARIANTS).replace("意大利", "義大利")


# 料理名後面緊接著這些字，就是另一道菜：
#   動物名＋內臟或副產品（三杯鴨「舌」、三杯鴨「血」、滷雞「爪」）；肉的部位（腿、翅、胸）仍算同一道
#   接著主食（蛤蜊湯「麵」、雞排「飯」、牛肉湯「麵」）
TITLE_ANIMALS = "雞鴨鵝豬牛羊魚蝦蟹"
TITLE_OFFAL = "舌血腸肝心胗胃爪掌頭皮骨蛋卵油尾腎肚筋"
TITLE_STAPLES = "麵飯粥米"   # 不含「粉」：韓式雜菜粉絲、花生糖粉這類仍是同一道菜或配料


def _find_all(t: str, n: str):
    i = t.find(n)
    while i >= 0:
        yield i
        i = t.find(n, i + 1)


def _plain_hit(t: str, n: str, i: int) -> bool:
    """標題 t 在位置 i 出現料理名 n：後面沒有接成另一道菜才算。"""
    nxt = t[i + len(n): i + len(n) + 1]
    if not nxt:
        return True
    if n[-1] in TITLE_ANIMALS and nxt in TITLE_OFFAL:
        return False
    if nxt in TITLE_STAPLES and n[-1] not in TITLE_STAPLES + "丼" and not n.endswith("粉"):   # 親子丼飯＝親子丼
        return False
    return True


DRINK_CATS = ("飲品類", "手搖飲類")
# 飲料的食譜標題出現這些字，做的是吃的東西（珍珠奶茶烏龍麵、烏龍拿鐵年糕麵包、奶茶布丁），不是飲料本身
DRINK_NOT_RE = re.compile(r"麵(?!茶)|飯|粥|麵包|蛋糕|吐司|餅|糕|布丁|凍|沙拉|魚|雞(?!尾)|鴨|湯|漬|醃|冰淇淋|雪糕|冰棒|酥|塔|派|捲|饅頭|司康|瑪芬|貝果|湯圓|豆花")   # 不含「鍋」：電鍋、壓力鍋是器具


def title_relevant(title: str, name: str, aliases: list[str] | None = None, category: str | None = None) -> bool:
    """標題含料理名（或別名）即相關；名稱三字以上時，名稱的兩字片段有六成出現在標題也算（如「浮水虱目魚羹」對「浮水魚羹」）。
    飲料（category 是飲品類、手搖飲類）的標題若出現名稱裡沒有的食物字（麵、麵包、蛋糕…），做的是吃的東西，不算。"""
    t = _norm_title(title)
    if category in DRINK_CATS:
        names = "".join(_norm_title(n) for n in [name, *(aliases or [])])
        if any(m.group() not in names and not t[:m.start()].endswith(("配", "佐", "搭")) for m in DRINK_NOT_RE.finditer(t)):
            return False
    for n in [name, *(aliases or [])]:
        n = _norm_title(n)
        if not n:
            continue
        hits = list(_find_all(t, n))
        if any(_plain_hit(t, n, i) for i in hits):
            return True
        if hits:
            continue   # 名稱有出現，但後面接成另一道菜（三杯鴨舌），也不用兩字片段放寬
        if len(n) >= 3:
            bg = [n[i:i + 2] for i in range(len(n) - 1)]
            if sum(b in t for b in bg) / len(bg) >= TITLE_BIGRAM_MIN:
                return True
    return False
