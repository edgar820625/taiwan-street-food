"""依料理清單到維基百科／維基共享資源找代表圖片（自由授權，會標示作者與授權）。

順序：
1. 中文維基百科條目的主圖（用料理名稱與別名找條目，會跟著重新導向）
2. 找不到時，到維基共享資源搜尋圖片檔（只收 jpg/png，排除地圖、標誌、圖示）
輸出 docs/data/wiki_photos.json：{料理編號: {url, page, file, author, license}}
已經找過的料理會跳過，重跑只補缺的。

  python -m tsfe wiki-images            # 找圖片網址
  python -m tsfe run wiki_photos_db     # （管線內）下載圖片並加入照片表，讓 CLIP 也能比對
"""
from __future__ import annotations

import csv
import html
import json
import re
import time

from . import config

API_ZH = "https://zh.wikipedia.org/w/api.php"
API_COMMONS = "https://commons.wikimedia.org/w/api.php"
OUT = config.ROOT / "docs" / "data" / "wiki_photos.json"
BAD = re.compile(r"(map|logo|icon|flag|seal|location|diagram|\.svg|\.gif|\.tif|地圖|標誌|位置|示意)", re.I)


def _session():
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = config.USER_AGENT
    return s


def _get(s, url, **params):
    params.update(format="json", formatversion=2)
    for attempt in range(3):
        try:
            r = s.get(url, params=params, timeout=30)
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            time.sleep(0.2)
            return r.json()
        except Exception as e:  # 網路錯誤時重試
            print("[wiki]", e)
            time.sleep(2)
    return {}


def _strip(s: str | None) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def page_image(s, titles: list[str]) -> tuple[str, str] | None:
    """回傳 (檔名, 條目網址)。"""
    data = _get(s, API_ZH, action="query", titles="|".join(titles[:10]), redirects=1, prop="pageimages", piprop="name",
                variant="zh-tw")
    pages = {p["title"]: p for p in data.get("query", {}).get("pages", []) if not p.get("missing")}
    order = []
    norm_map = {n["from"]: n["to"] for n in data.get("query", {}).get("normalized", [])}
    redir = {r["from"]: r["to"] for r in data.get("query", {}).get("redirects", [])}
    for t in titles:
        t2 = norm_map.get(t, t)
        t2 = redir.get(t2, t2)
        if t2 in pages and t2 not in order:
            order.append(t2)
    for t in order:
        img = pages[t].get("pageimage")
        if img and not BAD.search(img):
            return img, "https://zh.wikipedia.org/wiki/" + t.replace(" ", "_")
    return None


def commons_search(s, query: str) -> str | None:
    data = _get(s, API_COMMONS, action="query", list="search", srsearch=f"{query} filetype:bitmap", srnamespace=6, srlimit=8)
    for hit in data.get("query", {}).get("search", []):
        t = hit["title"]
        if re.search(r"\.(jpe?g|png|webp)$", t, re.I) and not BAD.search(t):
            return t.removeprefix("File:")
    return None


def file_info(s, filename: str) -> dict | None:
    data = _get(s, API_COMMONS, action="query", titles="File:" + filename, prop="imageinfo",
                iiprop="url|extmetadata", iiurlwidth=800)
    pages = data.get("query", {}).get("pages", [])
    if not pages or "imageinfo" not in pages[0]:
        return None
    ii = pages[0]["imageinfo"][0]
    meta = ii.get("extmetadata", {})
    return {"url": ii.get("thumburl") or ii.get("url"), "file_page": ii.get("descriptionurl"),
            "author": _strip(meta.get("Artist", {}).get("value"))[:120] or "未標示",
            "license": _strip(meta.get("LicenseShortName", {}).get("value")) or "見檔案頁"}


def fetch_all(limit: int | None = None) -> dict:
    s = _session()
    found = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    with open(config.SEED_DIR / "dishes.csv", encoding="utf-8") as f:
        dishes = list(csv.DictReader(f))[: limit or None]
    tried = 0
    for d in dishes:
        if d["id"] in found:
            continue
        tried += 1
        names = [d["name"]] + [a for a in d["aliases"].split("、") if a]
        hit = page_image(s, names)
        how = "zhwiki"
        fname, page = (hit if hit else (None, None))
        if not fname:
            for q in names[:2]:
                fname = commons_search(s, q)
                if fname:
                    how = "commons"
                    break
        if not fname:
            continue
        info = file_info(s, fname)
        if not info or not info["url"]:
            continue
        found[d["id"]] = {"name": d["name"], "file": fname, "page": page or info["file_page"], "via": how, **info}
        print(f"{d['id']} {d['name']} ← {how}: {fname}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"dishes": len(dishes), "with_photo": len(found), "tried_this_run": tried}
