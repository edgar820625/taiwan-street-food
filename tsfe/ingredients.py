"""食材行解析與份量換算。

把「鮮蚵 300g」「雞蛋 2顆」「地瓜粉 3大匙」「蔥 少許」這類寫法拆成
(原文, 標準食材, 數量, 單位, 克數, 換算依據)。密度與每顆重量都是初始值，請依實測修正。

換算依據（basis）：weight 重量單位、volume 體積×密度、piece 食材專屬的單位重、
default 單位的通用值（估計）、vague 「適量」的預設值（只給調味料、油、辛香料）。
default、vague 在網站上標示為估計值。參考表在 tsfe/portions.py。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import portions
from .lexicon import Lexicon, norm

CN_NUM = {"零": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}

# 單位 → 毫升或克（比對前會先把英文轉小寫，所以這裡的英文單位都寫小寫）
VOLUME_ML = {"大匙": 15, "大湯匙": 15, "湯匙": 15, "匙": 15, "湯杓": 15, "大勺": 15, "勺": 15, "瓢": 15, "tbsp": 15,
             "小匙": 5, "茶匙": 5, "小湯匙": 5, "小勺": 5, "tsp": 5,
             "杯": 240, "cup": 240, "米杯": 180, "量米杯": 180, "碗": 250, "飯碗": 250, "小碗": 200, "大碗": 400,
             "c.c.": 1, "c.c": 1, "cc": 1, "ml": 1, "毫升": 1, "公升": 1000, "升": 1000, "l": 1000}
WEIGHT_G = {"g": 1, "克": 1, "公克": 1, "kg": 1000, "公斤": 1000, "斤": 600, "台斤": 600, "兩": 37.5,
            "磅": 454, "lb": 454, "盎司": 28.35, "oz": 28.35}
# 大寫英文單位：「1T」是大匙、「1t」是小匙，只有這兩個要分大小寫
CASE_UNITS = {"T": "大匙", "t": "小匙"}
# 每「顆 / 個 / 隻 / 片 …」的重量（克）
PIECE_G = {"雞蛋": 55, "鴨蛋": 70, "皮蛋": 60, "鹹蛋黃": 15, "鵪鶉蛋": 10, "蒜頭": 5, "紅蔥頭": 5,
           "辣椒": 5, "蔥": 15, "洋蔥": 200, "番茄": 150, "馬鈴薯": 150, "地瓜": 200, "雞腿": 250,
           "吐司": 30, "檸檬": 80, "蘋果": 200, "芋頭": 600, "芹菜": 40, "九層塔": 20, "蝦": 15, "蝦仁": 8, "滷包": 10, "香菇": 15, "豆乾": 35, "蛋餅皮": 50, "春捲皮": 20, "潤餅皮": 25}
PIECE_UNITS = {"顆", "個", "粒", "隻", "條", "片", "根", "支", "枝", "塊", "張", "朵", "瓣", "尾", "把", "捲", "葉", "球", "株", "棵", "顆粒"}

# 「食材＋單位」的估計重量（克，初始值）。查不到時用 PIECE_G（每個多重），再查不到用該單位的通用值（"*"）。
# 料理常見寫法：米粉 2 捲、雞高湯 1 罐、大白菜 2 葉、芹菜 1 枝、蝦米 8 隻、冬粉 1 包、豆腐 1 盒…
UNIT_G = {
    "罐": {"雞高湯": 411, "玉米": 340, "鮪魚": 150, "椰奶": 400, "鳳梨": 565, "*": 350},
    "碗": {"白米": 200, "湯圓": 150, "雞高湯": 250, "水": 250, "*": 250},
    "包": {"冬粉": 40, "泡麵": 85, "鴻喜菇": 150, "豆芽菜": 300, "滷包": 10, "酵母": 7, "米粉": 250, "麵條": 300, "油麵": 300,
           "蝦米": 50, "柴魚": 30, "花生粉": 100, "地瓜粉": 500, "太白粉": 500},
    "盒": {"豆腐": 300, "豆芽菜": 300, "草莓": 250, "鴻喜菇": 150, "*": 300},
    "袋": {"*": 300},
    "捲": {"米粉": 50, "*": 50},
    "把": {"米粉": 100, "麵線": 100, "冬粉": 40, "麵條": 100, "九層塔": 20, "香菜": 20, "蔥": 60, "韭菜": 150, "小白菜": 150,
           "空心菜": 200, "地瓜葉": 200, "菠菜": 150, "青江菜": 150, "茼蒿": 150, "豆芽菜": 100, "*": 100},
    "葉": {"大白菜": 50, "高麗菜": 40, "生菜": 15, "九層塔": 1, "月桂葉": 1, "*": 30},
    "枝": {"芹菜": 40, "蔥": 15, "九層塔": 20, "香菜": 10, "*": 20},
    "支": {"芹菜": 40, "蔥": 15, "雞腿": 250, "玉米": 250, "*": 30},
    "根": {"紅蘿蔔": 150, "白蘿蔔": 800, "小黃瓜": 120, "玉米": 250, "芹菜": 40, "蔥": 15, "香蕉": 120, "牛蒡": 200, "辣椒": 5,
           "油條": 60, "*": 50},
    "條": {"紅蘿蔔": 150, "小黃瓜": 120, "茄子": 200, "地瓜": 200, "香腸": 50, "油條": 60, "絲瓜": 400, "白蘿蔔": 800, "魚片": 300,
           "虱目魚": 600, "*": 100},
    "尾": {"蝦": 15, "蝦仁": 8, "魚片": 400, "虱目魚": 600, "吳郭魚": 600, "*": 400},
    "隻": {"蝦": 15, "蝦米": 1, "蝦仁": 8, "雞腿": 250, "雞翅": 80, "雞肉": 1500, "紅蟳": 400, "小卷": 60, "花枝": 400, "鴨肉": 2000, "*": 100},
    "片": {"薑": 3, "吐司": 30, "火腿": 15, "起司": 20, "培根": 15, "海苔": 3, "豆皮": 10, "扁魚": 5, "檸檬": 5, "豬五花肉": 30,
           "豬肉": 30, "牛肉": 30, "鮭魚": 150, "魚片": 100, "雞胸肉": 150, "*": 10},
    "朵": {"香菇": 15, "*": 15},
    "顆": {"高麗菜": 1000, "大白菜": 1500, "鳳梨": 1200, "芒果": 300, "紅蘿蔔": 150, "白蘿蔔": 800, "*": None},
    "塊": {"豆腐": 150, "豆乾": 35, "黑糖": 20, "臭豆腐": 60, "雞高湯": 10, "*": None},
    "球": {"*": 100},
    "撮": {"*": 0.5},
    "滴": {"*": 0.05},
}
DENSITY = {"油": 0.92, "沙拉油": 0.92, "麻油": 0.92, "醬油": 1.15, "米酒": 0.98, "水": 1.0, "牛奶": 1.03,
           "糖": 0.85, "鹽": 1.2, "地瓜粉": 0.6, "太白粉": 0.6, "麵粉": 0.55, "蜂蜜": 1.4}
VAGUE = {"少許", "適量", "些許", "隨意", "依喜好", "酌量", "一點", "少量", "一些", "適當", "斟酌", "依個人", "隨喜", "視情況", "若干"}

UNITS = sorted(set(VOLUME_ML) | set(WEIGHT_G) | PIECE_UNITS | set(UNIT_G) | set(portions.UNIT_DEFAULT) | {"盤", "份", "瓶", "杯", "l"},
               key=len, reverse=True)
_U = "|".join(re.escape(u) for u in UNITS)
_SIZE = "|".join(portions.SIZE_SCALE)
# 阿拉伯數字可以沒有單位（「雞蛋 2」）；中文數字一定要接單位，避免把「三杯」「九層塔」「五香粉」當成數量
# 單位前可以有「小／大」（「薑 2小塊」「九層塔 1大把」）；「大匙」「小碗」本身就是單位，先比對完整單位
_UNIT_OR_SIZED = rf"(?:(?P<{{0}}>{_U})|(?P<{{1}}>{_SIZE})(?P<{{2}}>{_U}))"
QTY_RE = re.compile(rf"(?P<num>\d+(?:\.\d+)?(?:\s*又\s*\d+/\d+)?(?:\s*[/~～\-至到]\s*\d+(?:\.\d+)?)?)\s*{_UNIT_OR_SIZED.format('u1', 's1', 'v1')}?(?P<h1>半)?"
                    rf"|(?P<cn>[一二兩三四五六七八九十半]+)\s*{_UNIT_OR_SIZED.format('u2', 's2', 'v2')}(?P<h2>半)?")
FRACTIONS = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8"}


@dataclass
class ParsedIngredient:
    raw: str
    name: str | None
    qty: float | None
    unit: str | None
    grams: float | None
    optional: bool = False
    basis: str | None = None    # weight / volume / piece / default / vague（見檔頭說明）


def to_number(s: str | None) -> float | None:
    if not s:
        return None
    s = norm(s).replace("～", "~").replace("-", "~").replace("至", "~").replace("到", "~")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)又(\d+)/(\d+)", s)   # 1又1/2
    if m:
        return float(m.group(1)) + (float(m.group(2)) / float(m.group(3)) if float(m.group(3)) else 0)
    if "~" in s:  # 範圍取平均：2~3
        parts = [to_number(p) for p in s.split("~") if p]
        parts = [p for p in parts if p is not None]
        return sum(parts) / len(parts) if parts else None
    if "/" in s:
        a, _, b = s.partition("/")
        try:
            return float(a) / float(b)
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(s)
    except ValueError:
        pass
    if all(ch in CN_NUM for ch in s):
        if s == "十":
            return 10
        if "十" in s:
            a, _, b = s.partition("十")
            return (CN_NUM.get(a, 1) if a else 1) * 10 + (CN_NUM.get(b, 0) if b else 0)
        if len(s) == 2 and s[1] == "半":   # 「兩半」很少見，「一半」= 0.5
            return CN_NUM[s[0]] * 0.5 if s[0] == "一" else CN_NUM[s[0]] + 0.5
        total = 0.0
        for ch in s:
            total = total * 10 + CN_NUM[ch] if CN_NUM[ch] >= 1 else total + CN_NUM[ch]
        return total
    return None


# 標準食材 → 類型（決定體積密度、單位通用值、「適量」預設克數），依上位食材與大類判斷
KIND_BY_PARENT = {"油脂": "oil", "糖": "sugar", "鹽": "spice", "香料": "spice", "調味料": "spice", "醬油": "sauce", "調味醬": "sauce",
                  "醋": "sauce", "酒": "sauce", "高湯": "sauce", "辛香蔬菜": "aromatic", "香草": "aromatic", "澱粉": "starch",
                  "麵粉": "starch", "中藥材": "spice", "乾貨": "mushroom_dry", "魚製品": "seafood_dry", "藻類": "seafood_dry",
                  "豆製品": "bean", "豆類": "bean", "米": "grain", "穀物": "grain", "堅果": "nut", "種子": "nut", "茶": "drink"}
KIND_BY_GROUP = {"豬肉類": "meat", "禽肉類": "meat", "牛羊肉類": "meat", "海鮮水產": "seafood", "蛋類": "egg", "乳製品": "dairy",
                 "蔬菜": "veg", "菇蕈": "mushroom", "水果": "fruit", "豆類與豆製品": "bean", "穀物與澱粉": "grain",
                 "麵條與米製品": "grain", "堅果與種子": "nut", "茶與飲料": "drink", "加工品與半成品": "processed",
                 "魚漿製品": "processed", "醃漬品": "processed", "中藥材與香料": "spice", "調味料": "sauce", "油脂": "oil"}
KIND_BY_NAME = {"水": "water", "冰": "water", "油蔥酥": "aromatic_fried", "蒜酥": "aromatic_fried", "蝦米": "seafood_dry",
                "蝦皮": "seafood_dry", "小魚乾": "seafood_dry", "柴魚": "seafood_dry", "扁魚": "seafood_dry", "干貝": "seafood_dry",
                "桂圓": "fruit_dry", "紅棗": "fruit_dry", "烏梅": "fruit_dry", "枸杞": "fruit_dry", "泡打粉": "spice", "酵母": "spice",
                "味精": "spice", "白飯": "grain_cooked", "豬油": "oil", "辣油": "oil", "花生粉": "nut", "糖粉": "sugar"}


def kind_of(name: str | None, lx: Lexicon | None = None) -> str:
    if not name:
        return "other"
    if name in KIND_BY_NAME:
        return KIND_BY_NAME[name]
    if lx is not None:
        k = KIND_BY_PARENT.get(lx.parent.get(name, "")) or KIND_BY_GROUP.get(lx.group.get(name, ""))
        if k:
            return k
    return "other"


def to_grams(name: str | None, qty: float | None, unit: str | None, kind: str = "other", size: float = 1.0) -> tuple[float | None, str | None]:
    """回傳 (克數, 換算依據)。查表順序見 tsfe/portions.py 的說明。"""
    if qty is None:
        return None, None
    if name is None:
        # 食材名稱對不到，但寫了重量或容量（「陳皮 4 克」「沸水 1500 mL」）：克數照寫的算，容量先用密度 1。
        # 這些行算不出營養，但能讓總重量、份數估計更準；營養覆蓋率也會如實反映「有不認得的食材」。
        if unit in WEIGHT_G:
            return qty * WEIGHT_G[unit], "weight"
        if unit in VOLUME_ML:
            return qty * VOLUME_ML[unit], "volume"
        return None, None
    extra = portions.PIECE_EXTRA.get(name, {})
    dry = portions.DRY_FACTOR if kind in portions.DRY_KINDS else 1.0
    if not unit:
        if name in PIECE_G:
            return qty * PIECE_G[name], "piece"
        if "*" in extra:
            return qty * extra["*"], "piece"
        if qty >= 20:   # 「豬肉 300」沒寫單位：多半是克
            return qty, "weight"
        return None, None
    if unit in WEIGHT_G:
        return qty * WEIGHT_G[unit], "weight"
    table = UNIT_G.get(unit, {})
    if name in table and table[name] is not None:          # 本專案原有的「食材＋單位」表
        return qty * table[name] * size, "piece"
    if unit in PIECE_UNITS and name in PIECE_G:             # 本專案原有的每個重量
        return qty * PIECE_G[name] * size, "piece"
    if unit in extra:                                       # tsfe/portions.py 的食材專屬單位重
        return qty * extra[unit] * size, "piece"
    if unit in VOLUME_ML:
        dens = DENSITY.get(name) or portions.DENSITY_NAME.get(name) or portions.DENSITY_KIND.get(kind, 1.0)
        return qty * VOLUME_ML[unit] * dens, "volume"
    if "*" in extra and unit not in portions.CONTAINERS:
        return qty * extra["*"] * size, "piece"
    if table.get("*") is not None:
        return qty * table["*"] * size, "default"
    if unit in portions.UNIT_DEFAULT:
        return qty * portions.UNIT_DEFAULT[unit] * size * dry, "default"
    return None, None


# 煮熟的米飯：同義詞表把「白飯」「米飯」都對到白米（搜尋、冰箱推薦要當成同一樣食材），
# 但營養要分開算：生米每 100 g 約 350 kcal，煮熟的飯只有約 180 kcal（吸了水）。
# 營養計算時改用「白飯」這個鍵（data/nutrition/mapping.csv 對到 TFDA 的白飯）。
COOKED_RICE = re.compile(r"飯(?!匙|碗(?:量|裝))|粥")
NUTRITION_KEY_COOKED = {"白米": "白飯"}


def nutrition_key(name: str | None, raw: str | None) -> str | None:
    """營養計算用的食材鍵：白米寫成「白飯」「熟白飯」「米飯」時，用煮熟的白飯計算。"""
    if name in NUTRITION_KEY_COOKED and raw:
        head = re.split(r"\d|[一二兩三四五六七八九十半]|適量|少許", norm(raw), maxsplit=1)[0]   # 只看份量前面的名稱
        if COOKED_RICE.search(head) and not re.search(r"米粉|醋|生米|生白米", head):
            return NUTRITION_KEY_COOKED[name]
    return name


def split_line(raw: str) -> list[str]:
    """「芋頭1顆，油蔥少許」「豆芽菜，韭菜適量」這種一行寫好幾樣的，拆成多行。
    只有拆開後每段都像食材（有字、不是純數量）才拆；「米線或米粉」這種不拆。"""
    parts = [p.strip() for p in re.split(r"[，,；;]", raw) if p.strip()]
    # 「雞蛋 2顆，打散」「香菇4朵，泡軟切絲」後半是處理方式，不是另一樣食材
    parts = [p for p in parts if not re.fullmatch(r"(打|切|泡|洗|剁|去|備用|拌|醃|瀝|撕|拍|磨|刨)[\u4e00-\u9fff]{0,4}", p)]
    if len(parts) < 2 or any(re.fullmatch(r"[\d\s./~～\-一二兩三四五六七八九十半個顆片匙克g公克cc毫升ml適量少許]+", p, re.I) for p in parts):
        return [raw]
    return parts


SECTION = re.compile(r"^[\W_]*(食材|材料|調味料|調味|醬汁|醬料|淋醬|沾醬|醃料|內餡|餡料|外皮|油皮|油酥|麵糊|粉漿|裝飾|配料|其他|A|B|C)[\W_]*$")


# 冒號結尾、沒有數字的短行也是區段標題（「滷汁:」「麵糊材料：」「大腸燙煮：」「器具：」）。
# 冒號前只有一個字（「鹽：」）時仍當成沒寫用量的食材。
SECTION_COLON = re.compile(r"^[^\d０-９]{2,16}[:：]$")


def is_section(raw: str) -> bool:
    """「調味料：」「『食材』」「▛食材▟」「油皮」這類區段標題，不是食材。"""
    t = norm(raw).strip()
    if SECTION.match(t.rstrip(":：")):
        return True
    return bool(SECTION_COLON.match(t)) and not any(v in t for v in VAGUE)


# 名稱清洗：對不到標準名時，去掉處理方式、修飾字、切法再試（「蒜頭切末」→ 蒜頭、「帶皮五花豬肉絲」→ 豬五花肉）
_CUT = re.compile(r"(切|剁|拍|磨|刨|去|洗|泡|擦|壓|剝|撕|汆|燙|蒸熟|煮熟|炒香|炸過|退冰|瀝乾|打散|過篩|備用).*$")
_PREFIX = re.compile(r"^(新鮮|冷凍|有機|市售|現成|自製|自家|台灣|台式|日式|日本|美國|進口|國產|無糖|無鹽|純|特級|熟|生|乾燥|"
                     r"大顆|小顆|大|小|帶皮|去皮|去骨|帶骨|無骨|切片|切絲|薄切|厚切|粗|細|冷壓|初榨|常溫|室溫|傳統|古早味|一般|喜歡的|其他)+")
_SHAPE = re.compile(r"(絲|丁|末|片|塊|段|碎|泥|粒|圈|條|花)$")
LIQUID_END = re.compile(r"(醬|汁|露|膏|湯|高湯|水|酒)$")
_PAREN_G = re.compile(r"[（(]\s*(?:約|大約)?\s*(每[^）)\d]{0,2})?\s*(\d+(?:\.\d+)?)\s*(g|克|公克|kg|公斤)\s*[）)]", re.I)


def canon_name(name_part: str, lx: Lexicon) -> str | None:
    c = lx.canon(name_part)
    if c or not name_part:
        return c
    s = _CUT.sub("", name_part) or name_part
    for cand in (s, _PREFIX.sub("", s), _SHAPE.sub("", _PREFIX.sub("", s))):
        if cand and len(cand) >= 1 and cand != name_part:
            c = lx.canon(cand)
            if c:
                return c
    return None


def _prepare(raw: str) -> str:
    text = norm(raw)
    # 用表情符號當單位：「大🥄」「2🥄」→ 大匙／匙
    text = text.replace("大🥄", "大匙").replace("小🥄", "小匙").replace("🥄", "匙").replace("🍵", "杯")
    for k, v in FRACTIONS.items():
        text = text.replace(k, v)
    text = text.replace("ㄧ", "一").replace("两", "兩").replace("大約", "").replace("左右", "")
    text = re.sub(r"(\d)\+(\d+/\d+)", r"\1又\2", text)   # 「1+1/2 茶匙」
    text = re.sub(r"約(?=\d|[一二兩三四五六七八九十半])", "", text)
    # 「1T」是大匙、「1t」是小匙；其餘英文單位不分大小寫（「500 G」「100 CC」）
    text = re.sub(r"(?<=[\d/])T(?![a-zA-Z])", "大匙", text)
    text = re.sub(r"(?<=[\d/])t(?![a-zA-Z])", "小匙", text)
    return re.sub(r"(?<=\d)(\s*)([A-Za-z][A-Za-z.]*)", lambda m: m.group(1) + m.group(2).lower(), text)   # 「1500 mL」「500 G」也算


def parse_line(raw: str, lx: Lexicon) -> ParsedIngredient:
    text = _prepare(raw)
    optional = bool(re.search(r"(可省略|選用|optional|\(可不加\)|可略)", text))
    pm = _PAREN_G.search(text)   # 括號裡寫了重量：「火燒蝦仁1包（150克）」
    paren_g = float(pm.group(2)) * (1000 if pm.group(3).lower() in ("kg", "公斤") else 1) if pm else None
    paren_each = bool(pm and pm.group(1))
    vague = any(v in text for v in VAGUE)               # 括號裡的「（適量）」也算
    text = re.sub(r"[（(][^）)]*[）)]", "", text)        # 拿掉括號註解
    text = re.sub(r"[A-Za-z]{4,}.*$", "", text) if re.search(r"[\u4e00-\u9fff]", text) else text   # 「鹽 適量 salt to taste」
    if vague and not QTY_RE.search(text):
        for v in VAGUE:
            text = text.replace(v, "")
        name = canon_name(text.strip(" :：.、-"), lx)
        if paren_g:
            return ParsedIngredient(raw, name, None, None, paren_g, optional, "weight")
        g = portions.VAGUE_G.get(kind_of(name, lx))   # 只有調味料、油、辛香料給預設克數
        return ParsedIngredient(raw, name, None, None, g or None, optional, "vague" if g else None)
    for m in QTY_RE.finditer(text):
        name_part = text[:m.start()].strip(" :：.、-")
        if not name_part:
            continue
        name = canon_name(name_part, lx)
        qty = to_number(m["num"] or m["cn"])
        if qty is not None and (m["h1"] or m["h2"]):   # 「1碗半」「兩顆半」
            qty += 0.5
        unit = m["u1"] or m["v1"] or m["u2"] or m["v2"]
        size = portions.SIZE_SCALE.get(m["s1"] or m["s2"] or "", 1.0)
        kind = kind_of(name, lx)
        # 原文是醬汁、高湯這類液體，標準名卻是食材本身（番茄醬 → 番茄、柴魚高湯 → 柴魚）：密度用醬料的
        if LIQUID_END.search(name_part) and kind not in ("oil", "sauce", "water", "drink", "dairy", "sugar"):
            kind = "sauce"
        g, basis = to_grams(name, qty, unit, kind, size)
        if paren_g and basis != "weight":   # 括號裡寫的重量，名稱對不到也照算
            g, basis = (paren_g * (qty or 1) if paren_each else paren_g), "weight"
        return ParsedIngredient(raw, name, qty, unit, g, optional, basis)
    name = canon_name(text.strip(" :：.、-"), lx)
    if paren_g:
        return ParsedIngredient(raw, name, None, None, paren_g, optional, "weight")
    return ParsedIngredient(raw, name, None, None, None, optional)
