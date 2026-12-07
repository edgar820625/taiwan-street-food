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
