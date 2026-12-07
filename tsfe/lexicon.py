"""食材詞庫：同義詞 → 標準名、上位食材階層。

不需要資料庫，直接讀 data/seed/ingredients.csv，所以網站匯出與單元測試都能用。
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import config

VARIANTS = str.maketrans({"臺": "台", "葱": "蔥", "麪": "麵", "麫": "麵", "鷄": "雞", "蝨": "虱", "塩": "鹽"}
                         | dict(zip("鸡猪鱼虾鸭鹅汤鲜酱卤饭萝丝笋姜麦盐贝蛎鲍鳗鱿蚝鳕鲑鲈鳝蛏莲荞芦苋莴苹柠凤龙枣黄绿红乌腊肠蚬鲨鲔鳞饺馄饨团烧炖凉浓锅条粮饼绞块头钱鸽蛳鳅蚂虫鲫鲤苏诺带叶茧软丽",
                                    "雞豬魚蝦鴨鵝湯鮮醬滷飯蘿絲筍薑麥鹽貝蠣鮑鰻魷蠔鱈鮭鱸鱔蟶蓮蕎蘆莧萵蘋檸鳳龍棗黃綠紅烏臘腸蜆鯊鮪鱗餃餛飩糰燒燉涼濃鍋條糧餅絞塊頭錢鴿螄鰍螞蟲鯽鯉蘇諾帶葉繭軟麗")))   # 常見食材的簡體字
FULL2HALF = str.maketrans({chr(c): chr(c - 0xFEE0) for c in range(0xFF01, 0xFF5F)} | {"　": " "})

# 鄉鎮地名 → 縣市。料理名或查詢裡的地名（鹽水意麵的「鹽水」、關廟麵的「關廟」）不是食材，
# 查詢時當成地區條件，標註口感風味時也不把地名裡的字（鹽、水…）算進去。
# 「清水」「白水」這類也常當一般詞用的地名不列。
PLACES = {
    "鹽水": "台南", "關廟": "台南", "新營": "台南", "麻豆": "台南", "學甲": "台南", "佳里": "台南", "善化": "台南",
    "安平": "台南", "白河": "台南", "玉井": "台南", "東山": "台南", "官田": "台南", "七股": "台南", "將軍": "台南",
    "北港": "雲林", "斗六": "雲林", "虎尾": "雲林", "西螺": "雲林", "斗南": "雲林",
    "朴子": "嘉義", "布袋": "嘉義", "東石": "嘉義", "民雄": "嘉義",
    "鹿港": "彰化", "員林": "彰化", "北斗": "彰化", "溪湖": "彰化", "二林": "彰化",
    "大甲": "台中", "豐原": "台中", "東勢": "台中", "沙鹿": "台中", "霧峰": "台中",
    "竹山": "南投", "埔里": "南投", "集集": "南投", "魚池": "南投", "日月潭": "南投",
    "大溪": "桃園", "龍潭": "桃園", "中壢": "桃園", "大園": "桃園",
    "竹東": "新竹", "北埔": "新竹", "內灣": "新竹", "湖口": "新竹", "公館": "苗栗", "南庄": "苗栗", "大湖": "苗栗",
    "深坑": "新北", "淡水": "新北", "九份": "新北", "瑞芳": "新北", "三峽": "新北", "鶯歌": "新北", "烏來": "新北", "金山": "新北", "石碇": "新北", "坪林": "新北",
    "萬巒": "屏東", "東港": "屏東", "恆春": "屏東", "林邊": "屏東", "潮州": "屏東",
    "旗山": "高雄", "美濃": "高雄", "岡山": "高雄", "鳳山": "高雄", "鹽埕": "高雄", "旗津": "高雄", "茄萣": "高雄",
    "羅東": "宜蘭", "礁溪": "宜蘭", "蘇澳": "宜蘭", "頭城": "宜蘭", "三星": "宜蘭",
    "池上": "台東", "關山": "台東", "鹿野": "台東",
    "玉里": "花蓮", "瑞穗": "花蓮", "鳳林": "花蓮",
    "馬公": "澎湖",
}
PLACE_RE = re.compile("|".join(sorted(PLACES, key=len, reverse=True)))
# 前後接著動作時是一般詞，不是地名（「加鹽水煮」「泡鹽水」「鹽水浸泡」）
PLACE_NOT_BEFORE = "加用泡以放倒入沾浸淋灑撒調"
PLACE_NOT_AFTER = "煮泡浸醃燙洗沖漬滷蒸"


def is_place_at(text: str, start: int, end: int) -> bool:
    return not ((start > 0 and text[start - 1] in PLACE_NOT_BEFORE) or (end < len(text) and text[end] in PLACE_NOT_AFTER))


def strip_place(name: str, region: str | None = None) -> str:
    """料理名開頭是地名、而且和料理的地區一致時，去掉地名（鹽水意麵 → 意麵；鹽水雞的鹽水不是地名，不去）。"""
    for p in sorted(PLACES, key=len, reverse=True):
        if name.startswith(p) and len(name) > len(p) + 1 and (region is None or PLACES[p] in (region or "")):
            return name[len(p):]
    return name


def norm(s: str) -> str:
    """全形轉半形、去空白、統一台/臺。"""
    return re.sub(r"\s+", "", (s or "").translate(FULL2HALF)).translate(VARIANTS)


@dataclass
class Lexicon:
    parent: dict[str, str] = field(default_factory=dict)     # 標準名 → 上位食材
    group: dict[str, str] = field(default_factory=dict)      # 標準名 → 大類
    alias: dict[str, str] = field(default_factory=dict)      # 任何寫法 → 標準名
    children: dict[str, set[str]] = field(default_factory=dict)  # 上位食材 / 大類 → 標準名集合

    def canon(self, word: str) -> str | None:
        """把一個詞對到標準食材；對不到回傳 None。"""
        w = norm(word)
        if w in self.alias:
            return self.alias[w]
        # 去掉常見修飾再試一次：「新鮮牡蠣」「去殼蝦仁」「雞蛋2顆」
        w2 = re.sub(r"(新鮮|冷凍|去殼|去皮|洗淨|切片|切絲|切丁|切段|切末|切塊|拍碎|磨泥|少許|適量|些許)", "", w)
        if w2 in self.alias:
            return self.alias[w2]
        w2 = re.sub(r"[0-9０-９一二三四五六七八九十半兩.]+.*$", "", w2)
        if w2 in self.alias:
            return self.alias[w2]
        # 最長子字串比對（例：「台灣鯛魚片」→「魚片」）
        best = None
        for a, c in self.alias.items():
            if len(a) >= 2 and a in w and (best is None or len(a) > len(best[0])):
                best = (a, c)
        return best[1] if best else None

    def expand(self, word: str) -> set[str]:
        """查詢詞展開：可以是標準名、同義詞、上位食材或大類（例：「海鮮」）。"""
        w = norm(word)
        out: set[str] = set()
        c = self.canon(w)
        if c:
            out.add(c)
        if w in self.children:
            out |= self.children[w]
        return out

    def find_in_text(self, text: str) -> list[str]:
        """從一句話裡找出提到的食材（標準名，依出現順序）。"""
        t = norm(text)
        hits: list[tuple[int, int, str]] = []
        for a in sorted(self.alias, key=len, reverse=True):
            if len(a) < 1:
                continue
            for m in re.finditer(re.escape(a), t):
                span = (m.start(), m.end())
                if any(s < span[1] and span[0] < e for s, e, _ in hits):
                    continue
                hits.append((span[0], span[1], self.alias[a]))
        seen, out = set(), []
        for _, _, c in sorted(hits):
            if c not in seen:
                seen.add(c)
                out.append(c)
        return out


# 只拿來提味或熬湯的乾貨：查「海鮮」時不算數（但直接查「蝦米」仍找得到）
GARNISH = {"蝦米", "柴魚", "小魚乾", "扁魚"}

# 食譜常見寫法 → 標準名（補在同義詞表之外，避免動到 321 種的主表）
EXTRA_ALIASES: dict[str, str] = {}   # 已全部搬進 data/seed 的同義詞表；臨時補丁才放這裡

GROUP_WORDS = {
    "海鮮": "海鮮水產", "海產": "海鮮水產", "水產": "海鮮水產",
    "肉": None, "肉類": None,
}


@lru_cache(maxsize=4)
def load(path: str | None = None) -> Lexicon:
    path = Path(path or config.SEED_DIR / "ingredients.csv")
    lx = Lexicon()
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    extra = Path(path).with_name("ingredients_extra.csv")
    if extra.exists():
        rows += list(csv.DictReader(open(extra, encoding="utf-8")))
    if True:
        for r in rows:
            name = norm(r["name"])
            lx.parent[name] = norm(r["parent"])
            lx.group[name] = r["group"]
            lx.alias[name] = name
            for s in (r["synonyms"] or "").split("、"):
                s = norm(s)
                if s and s not in lx.alias:
                    lx.alias[s] = name
            lx.children.setdefault(norm(r["parent"]), set()).add(name)
            lx.children.setdefault(r["group"], set()).add(name)
    for a, c in EXTRA_ALIASES.items():
        if c in lx.parent:
            lx.alias.setdefault(a, c)
    for word, grp in GROUP_WORDS.items():
        if grp:
            lx.children[word] = set(lx.children.get(grp, set())) - GARNISH
    meat = set()
    for g in ("豬肉類", "牛羊肉類", "禽肉類"):
        meat |= lx.children.get(g, set())
    lx.children["肉"] = lx.children["肉類"] = meat
    return lx
