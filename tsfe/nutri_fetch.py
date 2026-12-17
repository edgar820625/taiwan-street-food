"""下載 TFDA / USDA 營養資料，並自動產生食材對照表（mapping.csv）的初稿。

  python -m tsfe nutrition-download
  python -m tsfe nutrition-automap

自動對照只填空白列，人工填過的不會被覆蓋。每列會寫上比對到的名稱與方式，方便人工檢查：
- TFDA：用標準名與同義詞比對「樣品名稱」「俗名」，偏好生鮮、未調理的樣品
- USDA：TFDA 找不到時，把中文名翻成英文（內建詞表，沒有的再用翻譯模型）比對 description，偏好 raw
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from pathlib import Path

from . import config
from .lexicon import load, norm

TFDA_URLS = [
    "https://data.fda.gov.tw/opendata/exportDataList.do?method=ExportData&InfoId=20&logType=3",
    "https://data.fda.gov.tw/opendata/exportDataList.do?method=ExportData&InfoId=20&logType=2",
]
USDA_PAGE = "https://fdc.nal.usda.gov/download-datasets"
USDA_FALLBACK = {
    "sr_legacy": "https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip",
}

# 常見食材英文名（USDA 比對用）
EN = {
    "白米": "rice white raw", "糯米": "rice glutinous raw", "在來米": "rice long-grain raw", "地瓜粉": "sweet potato starch", "太白粉": "potato starch",
    "麵粉": "wheat flour all-purpose", "麵條": "noodles wheat", "米粉": "rice noodles", "冬粉": "mung bean noodles", "豬五花肉": "pork belly raw",
    "豬肉": "pork fresh loin raw", "豬絞肉": "pork ground raw", "豬排骨": "pork spareribs raw", "豬腳": "pork feet raw", "豬油": "lard",
    "雞肉": "chicken broilers meat raw", "雞腿": "chicken leg raw", "雞胸肉": "chicken breast raw", "火雞肉": "turkey meat raw", "鴨肉": "duck meat raw",
    "牛肉": "beef chuck raw", "牛腱": "beef shank raw", "牛絞肉": "beef ground raw", "羊肉": "lamb raw", "雞蛋": "egg whole raw",
    "牡蠣": "oyster raw", "蝦仁": "shrimp raw", "蝦": "shrimp raw", "蛤蜊": "clam raw", "花枝": "cuttlefish raw", "魷魚": "squid raw",
    "虱目魚": "milkfish raw", "魚片": "fish fillet raw", "鮭魚": "salmon raw", "鮪魚": "tuna raw", "豆腐": "tofu raw", "豆乾": "tofu firm",
    "高麗菜": "cabbage raw", "大白菜": "chinese cabbage raw", "小白菜": "bok choy raw", "韭菜": "chives raw", "蔥": "onions spring raw",
    "洋蔥": "onions raw", "番茄": "tomatoes raw", "紅蘿蔔": "carrots raw", "白蘿蔔": "radishes oriental raw", "竹筍": "bamboo shoots raw",
    "香菇": "mushrooms shiitake raw", "芋頭": "taro raw", "地瓜": "sweet potato raw", "馬鈴薯": "potatoes raw", "玉米": "corn sweet raw",
    "小黃瓜": "cucumber raw", "苦瓜": "bitter melon raw", "茄子": "eggplant raw", "豆芽菜": "mung bean sprouts raw", "九層塔": "basil fresh",
    "蒜頭": "garlic raw", "薑": "ginger root raw", "辣椒": "peppers hot chili raw", "香菜": "coriander leaves raw", "芹菜": "celery raw",
    "花生": "peanuts raw", "芝麻": "sesame seeds", "紅豆": "beans adzuki raw", "綠豆": "mung beans raw", "黃豆": "soybeans raw",
    "醬油": "soy sauce", "糖": "sugars granulated", "冰糖": "sugars granulated", "黑糖": "sugars brown", "鹽": "salt table",
    "米酒": "alcoholic beverage rice sake", "麻油": "oil sesame", "沙拉油": "oil vegetable", "牛奶": "milk whole", "奶油": "butter salted", "起司": "cheese cheddar",
    "吐司": "bread white", "美乃滋": "mayonnaise", "番茄醬": "catsup", "蜂蜜": "honey", "檸檬": "lemons raw", "芒果": "mangos raw",
    "鳳梨": "pineapple raw", "木瓜": "papaya raw", "香蕉": "bananas raw", "草莓": "strawberries raw", "椰奶": "coconut milk", "培根": "bacon",
    "火腿": "ham sliced", "香腸": "sausage pork", "海帶": "seaweed kelp raw", "紫菜": "seaweed laver dried", "海苔": "seaweed laver dried",
}
PROCESSED = re.compile(r"(罐頭|即食|調理|調味|油炸|炸|滷|醃|乾燥|乾|粉末|湯|醬|飲料|冷凍|熟|蛋酥|蜜|烤|燻|酥)")
# 煮熟的樣品（白飯、稀飯）：食材本身是生的時候不要對到它（白米曾被對到「白飯」，熱量少了將近一半）
COOKED = re.compile(r"飯|粥")
# 優先比對的 TFDA 樣品名稱：自動比對容易選錯的食材（糖曾被對到「果糖」）
PREFER = {"白米": ["白米", "精白米", "蓬萊米", "粳米", "稉米", "梗米"], "糖": ["白砂糖", "砂糖", "細砂糖", "特砂"]}
# 只在營養計算用到的鍵（不是同義詞表的標準食材）：自動對照時一起補上
EXTRA_KEYS = {"白飯": ["白飯", "白米飯", "米飯"]}
USDA_BAD = {"backfat", "babyfood", "dehydrated", "frozen", "canned", "wild", "fried", "breaded", "cooked", "imitation", "infant", "fast", "restaurant"}


def _get(url: str, timeout: int = 120) -> bytes:
    import requests
    r = requests.get(url, timeout=timeout, headers={"User-Agent": config.USER_AGENT})
    r.raise_for_status()
    return r.content


def _tfda_rows(blob: bytes) -> list[dict]:
    if blob[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(blob))
        name = next(n for n in z.namelist() if n.lower().endswith((".csv", ".json", ".xml")))
        blob = z.read(name)
        if name.lower().endswith(".json"):
            return json.loads(blob.decode("utf-8-sig"))
    text = blob.decode("utf-8-sig", errors="ignore")
    if text.lstrip().startswith("["):
        return json.loads(text)
    return list(csv.DictReader(io.StringIO(text)))


def download() -> dict:
    out = {}
    config.NUTRI_DIR.mkdir(parents=True, exist_ok=True)
    tfda = config.NUTRI_DIR / "tfda.csv"
    if not tfda.exists():
        for u in TFDA_URLS:
            try:
                rows = _tfda_rows(_get(u, 300))
            except Exception as e:  # 換下一個格式
                print("[tfda]", u, e)
                continue
            if rows and "分析項" in rows[0]:
                with open(tfda, "w", encoding="utf-8", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                    w.writeheader()
                    w.writerows(rows)
                break
    out["tfda"] = tfda.exists()
    usda = config.NUTRI_DIR / "usda"
    if not (usda / "food.csv").exists():
        usda.mkdir(parents=True, exist_ok=True)
        links = []
        try:
            page = _get(USDA_PAGE).decode("utf-8", errors="ignore")
            links = sorted(set(re.findall(r'https://fdc\.nal\.usda\.gov/fdc-datasets/FoodData_Central_(?:foundation_food|sr_legacy_food)_csv_[\d-]+\.zip', page)))
        except Exception as e:
            print("[usda page]", e)
        if not any("sr_legacy" in x for x in links):
            links.append(USDA_FALLBACK["sr_legacy"])
        merged: dict[str, list] = {"food.csv": [], "food_nutrient.csv": []}
        headers: dict[str, list] = {}
        for link in links:
            try:
                z = zipfile.ZipFile(io.BytesIO(_get(link, 600)))
            except Exception as e:
                print("[usda]", link, e)
                continue
            for n in z.namelist():
                base = n.split("/")[-1]
                if base in merged:
                    rows = list(csv.reader(io.StringIO(z.read(n).decode("utf-8", errors="ignore"))))
                    headers[base] = rows[0]
                    merged[base] += rows[1:]
        for base, rows in merged.items():
            if rows:
                with open(usda / base, "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(headers[base])
                    w.writerows(rows)
    out["usda"] = (usda / "food.csv").exists()
    return out


def _tfda_index() -> list[tuple[str, str, str]]:
    path = config.NUTRI_DIR / "tfda.csv"
    if not path.exists():
        return []
    seen, out = set(), []
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            code = r.get("整合編號") or r.get("整合編碼")
            if code and code not in seen:
                seen.add(code)
                out.append((code, norm(r.get("樣品名稱", "")), norm(r.get("俗名", ""))))
    return out


def _usda_index() -> list[tuple[str, str]]:
    path = config.NUTRI_DIR / "usda" / "food.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [(r["fdc_id"], r["description"].lower()) for r in csv.DictReader(f)]


def _best_tfda(names: list[str], idx, with_score: bool = False):
    """names[0] 是標準名，其餘是同義詞；用同義詞比對到的分數較差。
    加工過或煮熟的樣品（標準名本身不是）加 5 分；with_score 時回傳 (編號, 名稱, 分數)。"""
    best = None
    for code, name, common in idx:
        commons = [c for c in re.split(r"[、,，;；\s]+", common) if c]
        for k, n in enumerate(names):
            if len(n) < 2:
                continue
            syn_pen = 0 if k == 0 else 2
            if n == name:
                score = syn_pen
            elif n in commons:
                score = 1 + syn_pen
            elif re.match(re.escape(n) + r"[(（,，\s]", name):     # 「雞蛋(土雞蛋)」這種括號說明
                score = 1 + syn_pen + 0.1 * (len(name) - len(n))
            else:
                continue
            if PROCESSED.search(name) and not PROCESSED.search(n):
                score += 5
            if COOKED.search(name) and not COOKED.search(names[0]):
                score += 5
            if "有機" in name or "取樣" in name:
                score += 0.5
            if best is None or score < best[0]:
                best = (score, code, name)
    if not best:
        return None
    return (best[1], best[2], best[0]) if with_score else (best[1], best[2])


def _best_usda(en: str, idx) -> tuple[str, str] | None:
    words = [w for w in re.split(r"[\s,]+", en.lower()) if w]
    best = None
    for fid, desc in idx:
        toks = set(re.split(r"[\s,()]+", desc))
        hit = sum(1 for w in words if w in toks)
        if hit < len(words) * 0.75 or (toks & USDA_BAD and not set(words) & USDA_BAD):
            continue
        score = hit / len(words) - 0.01 * len(toks) + (0.2 if "raw" in toks else 0)
        if best is None or score > best[0]:
            best = (score, fid, desc)
    return (best[1], best[2]) if best and best[0] >= 0.5 else None


def automap() -> dict:
    lx = load()
    path = config.NUTRI_DIR / "mapping.csv"
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig"))) if path.exists() else []
    tfda, usda = _tfda_index(), _usda_index()
    syn: dict[str, list[str]] = {}
    for a, c in lx.alias.items():
        syn.setdefault(c, []).append(a)
    have = {r["ingredient"] for r in rows}
    rows += [{"ingredient": k} for k in EXTRA_KEYS if k not in have]
    for r in rows:   # 自動填的每次重算；人工填的（how 不是 auto 開頭）保留
        if (r.get("how") or "").startswith("auto"):
            r["source"] = r["ref"] = r["matched"] = r["how"] = ""
    need_en = [r["ingredient"] for r in rows if not r.get("ref") and r["ingredient"] not in EN]
    translated = {}
    if need_en and usda:
        try:
            from .embedding import Translator
            translated = dict(zip(need_en, Translator()(need_en)))
        except Exception as e:
            print("[translate]", e)
    filled = {"tfda": 0, "usda": 0}
    for r in rows:
        if r.get("ref"):
            continue
        ing = r["ingredient"]
        hit = None
        if tfda and ing in PREFER:   # 先用指定的樣品名稱，對到的不是加工品或熟食才採用
            h = _best_tfda(PREFER[ing], tfda, with_score=True)
            hit = h[:2] if h and h[2] < 5 else None
        if tfda and not hit:
            h = _best_tfda([ing] + EXTRA_KEYS.get(ing, []) + syn.get(ing, []), tfda, with_score=True)
            # 只對到加工品或熟食時，USDA 有生鮮的就改用 USDA
            if h and h[2] >= 5 and EN.get(ing) and usda and _best_usda(EN[ing], usda):
                h = None
            hit = h[:2] if h else None
        if hit:
            r.update(source="tfda", ref=hit[0], matched=hit[1], how="auto")
            filled["tfda"] += 1
            continue
        en = EN.get(ing) or translated.get(ing)
        hit = _best_usda(en, usda) if en and usda else None
        if hit:
            r.update(source="usda", ref=hit[0], matched=hit[1], how=f"auto:{en}")
            filled["usda"] += 1
    fields = ["ingredient", "source", "ref", "matched", "how"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})
    filled["total"] = len(rows)
    filled["mapped"] = sum(1 for r in rows if r.get("ref"))
    return filled
