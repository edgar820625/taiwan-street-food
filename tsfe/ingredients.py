"""食材行解析與份量換算。

把「鮮蚵 300g」「雞蛋 2顆」「地瓜粉 3大匙」「蔥 少許」這類寫法拆成
(原文, 標準食材, 數量, 單位, 克數)。密度與每顆重量都是初始值，請依實測修正。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .lexicon import Lexicon, norm

CN_NUM = {"零": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}

# 單位 → 毫升或克
VOLUME_ML = {"大匙": 15, "湯匙": 15, "T": 15, "tbsp": 15, "小匙": 5, "茶匙": 5, "t": 5, "tsp": 5,
             "杯": 240, "米杯": 180, "c.c.": 1, "cc": 1, "ml": 1, "毫升": 1, "公升": 1000, "L": 1000}
WEIGHT_G = {"g": 1, "克": 1, "公克": 1, "kg": 1000, "公斤": 1000, "斤": 600, "台斤": 600, "兩": 37.5}
# 每「顆 / 個 / 隻 / 片 …」的重量（克）
PIECE_G = {"雞蛋": 55, "鴨蛋": 70, "皮蛋": 60, "鹹蛋黃": 15, "鵪鶉蛋": 10, "蒜頭": 5, "紅蔥頭": 5,
           "辣椒": 5, "蔥": 15, "洋蔥": 200, "番茄": 150, "馬鈴薯": 150, "地瓜": 200, "雞腿": 250,
           "吐司": 30, "檸檬": 80, "蘋果": 200, "芋頭": 600, "芹菜": 40, "九層塔": 20, "蝦": 15, "蝦仁": 8, "滷包": 10, "香菇": 15, "豆乾": 35, "蛋餅皮": 50, "春捲皮": 20, "潤餅皮": 25}
PIECE_UNITS = {"顆", "個", "粒", "隻", "條", "片", "根", "支", "塊", "張", "朵", "瓣", "尾", "把"}
DENSITY = {"油": 0.92, "沙拉油": 0.92, "麻油": 0.92, "醬油": 1.15, "米酒": 0.98, "水": 1.0, "牛奶": 1.03,
           "糖": 0.85, "鹽": 1.2, "地瓜粉": 0.6, "太白粉": 0.6, "麵粉": 0.55, "蜂蜜": 1.4}
VAGUE = {"少許", "適量", "些許", "隨意", "依喜好", "酌量", "一點"}

UNITS = sorted(set(VOLUME_ML) | set(WEIGHT_G) | PIECE_UNITS | {"匙", "包", "盒", "罐", "碗", "袋", "盤", "份", "瓶", "撮", "滴", "杯"}, key=len, reverse=True)
_U = "|".join(re.escape(u) for u in UNITS)
# 阿拉伯數字可以沒有單位（「雞蛋 2」）；中文數字一定要接單位，避免把「三杯」「九層塔」「五香粉」當成數量
QTY_RE = re.compile(rf"(?P<num>\d+(?:\.\d+)?(?:\s*[/~～\-]\s*\d+(?:\.\d+)?)?)\s*(?P<u1>{_U})?|(?P<cn>[一二兩三四五六七八九十半]+)\s*(?P<u2>{_U})")


@dataclass
class ParsedIngredient:
    raw: str
    name: str | None
    qty: float | None
    unit: str | None
    grams: float | None
    optional: bool = False


def to_number(s: str | None) -> float | None:
    if not s:
        return None
    s = norm(s).replace("～", "~").replace("-", "~")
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
        total = 0.0
        for ch in s:
            total = total * 10 + CN_NUM[ch] if CN_NUM[ch] >= 1 else total + CN_NUM[ch]
        return total
    return None


def to_grams(name: str | None, qty: float | None, unit: str | None) -> float | None:
    if qty is None:
        return None
    if not unit:
        return qty * PIECE_G[name] if name in PIECE_G else None
    if unit in WEIGHT_G:
        return qty * WEIGHT_G[unit]
    if unit in VOLUME_ML:
        dens = DENSITY.get(name or "", 1.0)
        return qty * VOLUME_ML[unit] * dens
    if unit in PIECE_UNITS and name in PIECE_G:
        return qty * PIECE_G[name]
    return None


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


def is_section(raw: str) -> bool:
    """「調味料：」「『食材』」「▛食材▟」「油皮」這類區段標題，不是食材。"""
    return bool(SECTION.match(norm(raw).rstrip(":：")))


def parse_line(raw: str, lx: Lexicon) -> ParsedIngredient:
    text = norm(raw)
    optional = bool(re.search(r"(可省略|選用|optional|\(可不加\))", text))
    text = re.sub(r"[（(][^）)]*[）)]", "", text)        # 拿掉括號註解
    text = re.sub(r"[A-Za-z]{4,}.*$", "", text) if re.search(r"[\u4e00-\u9fff]", text) else text   # 「鹽 適量 Salt to taste」
    for v in VAGUE:
        if v in text:
            name_part = text.replace(v, "")
            return ParsedIngredient(raw, lx.canon(name_part), None, None, None, optional)
    for m in QTY_RE.finditer(text):
        name_part = text[:m.start()].strip(" :：.、-")
        if not name_part:
            continue
        name = lx.canon(name_part)
        qty = to_number(m["num"] or m["cn"])
        unit = m["u1"] or m["u2"]
        return ParsedIngredient(raw, name, qty, unit, to_grams(name, qty, unit), optional)
    return ParsedIngredient(raw, lx.canon(text.strip(" :：.、-")), None, None, None, optional)
