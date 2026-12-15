"""依料理清單到維基百科／維基共享資源找代表圖片（自由授權，會標示作者與授權）。

順序（寧可沒有圖，也不要放錯圖）：
1. 維基共享資源搜尋，檔名裡直接出現料理名稱或別名的照片
2. 中文維基百科條目的主圖，且條目名稱就是料理名稱或別名。
   若維基把料理名稱導向另一個條目（例：「波霸奶茶」→「珍珠奶茶」），只有兩者是同類料理
   （名稱結尾至少兩個字相同，如「…奶茶」）才採用，並註明圖片取自哪個條目；
   導向食材或泛稱條目（例：「飛魚湯」→「飛魚」）不採用。
只收 jpg/png，排除地圖、標誌、圖示。網站優先顯示食譜照片，維基圖片只用在沒有食譜照片的料理。
輸出 docs/data/wiki_photos.json：{料理編號: {url, page, file, author, license}}
3. 前兩項都找不到、而且也沒有食譜照片的料理：Openverse（api.openverse.org，彙整 Flickr、維基共享資源等
   Creative Commons／公眾領域圖片），標題要包含料理名稱或別名才採用，記錄作者、授權與來源頁。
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
EXTRA = config.ROOT / "docs" / "data" / "wiki_extra.json"   # 照片太少的料理另外補的自由授權照片
BAD = re.compile(r"(map|logo|icon|flag|seal|location|diagram|\.svg|\.gif|\.tif|地圖|標誌|位置|示意)", re.I)
# 檔名看得出是店面、招牌、街景、活動照（不是料理本身）；Panoramio 是地點照片分享網站，幾乎都是街景店面
SCENE = re.compile(r"(shop ?sign|storefront|\bstore\b|panoramio|店面|店一景|一景|攤車位|接見|招牌(?!菜))", re.I)


def _load_reject() -> set[str]:
    """data/seed/photo_reject.csv：人工看過、不是料理本身的圖片，永遠不再採用。"""
    p = config.SEED_DIR / "photo_reject.csv"
    if not p.exists():
        return set()
    with open(p, encoding="utf-8") as f:
        return {x for r in csv.DictReader(f) for x in (r["file"], r["url"]) if x}


REJECT = _load_reject()


def bad_image(name: str, url: str = "") -> bool:
    n = (name or "").removeprefix("File:")
    if n.startswith("Food "):   # Flickr 使用者「Food 菜名, 菜名, 店名」系列，都是菜的照片
        return BAD.search(n) is not None or n in REJECT
    return BAD.search(n) is not None or SCENE.search(n) is not None or n in REJECT or n.replace(" ", "_") in REJECT or (url in REJECT if url else False)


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


def _same_kind(a: str, b: str) -> bool:
    """名稱結尾至少兩個字相同（波霸奶茶／珍珠奶茶），才算同類料理。"""
    a, b = _n(a), _n(b)
    return len(a) >= 2 and len(b) >= 2 and a[-2:] == b[-2:]


def same_dish_variant(a: str, b: str, lx) -> bool:
    """兩個名稱只差在同一類食材（波霸奶茶／珍珠奶茶：波霸、珍珠都是粉圓）才算同一道菜的變化；
    差在不同食材（大腸／蚵仔）、或一邊多了做法、口味（炸銀絲卷、麻辣臭豆腐）都不算。"""
    a, b = _n(a), _n(b)
    i = 0
    while i < min(len(a), len(b)) and a[-1 - i] == b[-1 - i]:
        i += 1
    pa, pb = a[:len(a) - i], b[:len(b) - i]
    if not pa or not pb:
        return False
    ca, cb = lx.canon(pa), lx.canon(pb)
    return bool(ca and cb and (ca == cb or (lx.parent.get(ca) and lx.parent.get(ca) == lx.parent.get(cb))))


def page_image(s, titles: list[str], others: set[str] = frozenset(), lx=None) -> tuple[str, str, str | None] | None:
    """回傳 (檔名, 條目網址, 被導向的條目名稱或 None)。"""
    data = _get(s, API_ZH, action="query", titles="|".join(titles[:10]), redirects=1, prop="pageimages", piprop="name",
                variant="zh-tw")
    pages = {p["title"]: p for p in data.get("query", {}).get("pages", []) if not p.get("missing")}
    order = []
    norm_map = {n["from"]: n["to"] for n in data.get("query", {}).get("normalized", [])}
    redir = {r["from"]: r["to"] for r in data.get("query", {}).get("redirects", [])}
    wanted = {_n(t) for t in titles}
    order, redirected = [], []
    for t in titles:
        t1 = norm_map.get(t, t)
        t2 = redir.get(t1, t1)
        if t2 not in pages:
            continue
        if _n(t2) in wanted:                                   # 條目名稱就是料理名稱或別名
            if t2 not in order:
                order.append(t2)
        elif (t1 in redir and _same_kind(t, t2) and t2 not in redirected
              and (_n(t2) not in others or (lx is not None and same_dish_variant(t, t2, lx)))):
            # 同義導向到同類料理；導向的條目若是清單裡另一道料理，只有兩者只差在同類食材時才採用
            # （波霸奶茶→珍珠奶茶可以；大腸麵線→蚵仔麵線、炸銀絲卷→銀絲卷不行）
            redirected.append(t2)
    for t in order + redirected:
        img = pages[t].get("pageimage")
        if img and not bad_image(img):
            return img, "https://zh.wikipedia.org/wiki/" + t.replace(" ", "_"), (t if t in redirected else None)
    return None


def _n(s: str) -> str:
    return re.sub(r"\s+", "", s or "").replace("臺", "台").replace("_", "")


def commons_search(s, query: str, must: list[str]) -> str | None:
    """檔名必須包含 must 裡的某個名稱。"""
    data = _get(s, API_COMMONS, action="query", list="search", srsearch=f'"{query}" filetype:bitmap', srnamespace=6, srlimit=20)
    keys = [_n(m) for m in must if len(m) >= 2]
    for hit in data.get("query", {}).get("search", []):
        t = hit["title"]
        if re.search(r"\.(jpe?g|png|webp)$", t, re.I) and not bad_image(t) and any(k in _n(t) for k in keys):
            return t.removeprefix("File:")
    return None


API_OPENVERSE = "https://api.openverse.org/v1/images/"
OV_BAD = re.compile(r"(水彩|速寫|素描|插畫|手繪|sketch|drawing|illustration|watercolou?r|像|似)", re.I)


def ov_title_ok(title: str, keys: list[str]) -> bool:
    """Openverse 標題檢查：要含料理名；不是畫作、不是「跟○○很像」；名稱後面沒有接別的主食字（蛤蜊湯「麵」）；
    不是一長串 hashtag 或很長的貼文（通常是整桌菜或遊記）。"""
    t = _n(title)
    if OV_BAD.search(title) or len(title) > 60 or title.count("#") >= 3:
        return False
    for k in keys:
        i = t.find(k)
        if i >= 0 and t[i + len(k): i + len(k) + 1] not in ("麵", "飯", "粉", "粥", "冬", "米"):
            return True
    return False


def openverse_search(s, names: list[str]) -> dict | None:
    """Openverse 搜尋：標題要包含料理名稱或別名（寧可沒有圖，也不要放錯圖）。"""
    keys = [_n(m) for m in names if len(_n(m)) >= 2]
    for q in names[:2]:
        try:
            r = s.get(API_OPENVERSE, params={"q": q, "page_size": 20, "mature": "false"}, timeout=30)
            if r.status_code == 429:
                print("[openverse] 達到次數上限，這次先停")
                return {"_stop": True}
            r.raise_for_status()
            time.sleep(1.0)
        except Exception as e:
            print("[openverse]", e)
            continue
        for x in r.json().get("results", []):
            title = x.get("title") or ""
            if (ov_title_ok(title, keys) and not bad_image(title, x.get("url") or "")
                    and min(x.get("width") or 999, x.get("height") or 999) >= 300):
                lic = (x.get("license") or "").upper()
                lic = "CC0" if lic == "CC0" else "公眾領域" if lic in ("PDM", "PD") else f"CC {lic} {x.get('license_version') or ''}".strip()
                return {"url": x.get("url"), "file": title, "file_page": x.get("foreign_landing_url"),
                        "page": x.get("foreign_landing_url"), "author": (x.get("creator") or "未標示")[:120],
                        "license": lic, "source": f"Openverse／{x.get('source') or x.get('provider') or ''}".rstrip("／")}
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


def fetch_all(limit: int | None = None, redo: bool = False) -> dict:
    s = _session()
    found = {} if redo or not OUT.exists() else json.loads(OUT.read_text(encoding="utf-8"))
    with open(config.SEED_DIR / "dishes.csv", encoding="utf-8") as f:
        dishes = list(csv.DictReader(f))[: limit or None]
    tried = 0
    # 已經有食譜照片的料理，不用再到 Openverse 找
    has_photo: set[str] = set()
    gal = config.ROOT / "docs" / "data" / "gallery.json"
    if gal.exists():
        has_photo = {k for k, v in json.loads(gal.read_text(encoding="utf-8")).items() if any(not (g.get("source") or "").startswith(("維基", "Openverse")) for g in v)}
    ov_stop = False
    from .lexicon import load
    lx = load()
    all_names: dict[str, str] = {}
    with open(config.SEED_DIR / "dishes.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            for x in [r["name"]] + [a for a in r["aliases"].split("、") if a]:
                all_names.setdefault(_n(x), r["id"])
    for d in dishes:
        if d["id"] in found:
            continue
        tried += 1
        names = [d["name"]] + [a for a in d["aliases"].split("、") if a]
        fname, page, how, article = None, None, "commons", None
        for q in names[:3]:
            fname = commons_search(s, q, names)
            if fname:
                break
        if not fname:
            hit = page_image(s, names, {k for k, v in all_names.items() if v != d["id"]}, lx)
            if hit:
                fname, page, article = hit
                how = "zhwiki-redirect" if article else "zhwiki"
        if not fname:
            if d["id"] not in has_photo and not ov_stop:
                hit = openverse_search(s, names)
                if hit and hit.get("_stop"):
                    ov_stop = True
                elif hit:
                    found[d["id"]] = {"name": d["name"], "via": "openverse", **hit}
                    print(f"{d['id']} {d['name']} ← openverse: {hit['file']}（{hit['license']}）")
            continue
        info = file_info(s, fname)
        if not info or not info["url"]:
            continue
        found[d["id"]] = {"name": d["name"], "file": fname, "page": page or info["file_page"], "via": how, "source": "維基共享資源", **info}
        if article:
            found[d["id"]]["note"] = f"取自維基百科「{article}」條目（維基將「{d['name']}」導向此條目）"
        print(f"{d['id']} {d['name']} ← {how}: {fname}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"dishes": len(dishes), "with_photo": len(found), "tried_this_run": tried}


def _ov_license(x: dict) -> str:
    lic = (x.get("license") or "").upper()
    return "CC0" if lic == "CC0" else "公眾領域" if lic in ("PDM", "PD") else f"CC {lic} {x.get('license_version') or ''}".strip()


def commons_search_all(s, query: str, must: list[str], k: int) -> list[str]:
    """和 commons_search 相同的檔名檢查，但回傳最多 k 個檔名。"""
    data = _get(s, API_COMMONS, action="query", list="search", srsearch=f'"{query}" filetype:bitmap', srnamespace=6, srlimit=30)
    keys = [_n(m) for m in must if len(m) >= 2]
    out = []
    for hit in data.get("query", {}).get("search", []):
        t = hit["title"]
        if re.search(r"\.(jpe?g|png|webp)$", t, re.I) and not bad_image(t) and any(k_ in _n(t) for k_ in keys):
            out.append(t.removeprefix("File:"))
            if len(out) >= k:
                break
    return out


def openverse_search_all(s, names: list[str], k: int) -> list[dict] | None:
    """和 openverse_search 相同的標題檢查，但回傳最多 k 張；達到次數上限回傳 None。"""
    keys = [_n(m) for m in names if len(_n(m)) >= 2]
    out, seen = [], set()
    for q in names[:2]:
        try:
            # 匿名使用每頁最多 20 筆（超過會回 401）
            r = s.get(API_OPENVERSE, params={"q": q, "page_size": 20, "mature": "false"}, timeout=30)
            if r.status_code in (401, 429):
                print("[openverse] 達到次數上限，這次先停")
                return None
            r.raise_for_status()
            time.sleep(1.0)
        except Exception as e:
            print("[openverse]", e)
            continue
        for x in r.json().get("results", []):
            title, url = x.get("title") or "", x.get("url") or ""
            if url in seen or not ov_title_ok(title, keys) or bad_image(title, url) \
                    or min(x.get("width") or 999, x.get("height") or 999) < 300:
                continue
            seen.add(url)
            out.append({"url": url, "file": title, "file_page": x.get("foreign_landing_url"), "page": x.get("foreign_landing_url"),
                        "author": (x.get("creator") or "未標示")[:120], "license": _ov_license(x),
                        "source": f"Openverse／{x.get('source') or x.get('provider') or ''}".rstrip("／"), "via": "openverse"})
            if len(out) >= k:
                return out
    return out


# 補照片的標題要更嚴格（Flickr 標題常是遊記、店家整份菜單或周邊商品）：
# 不能提到別道菜或別種吃法，也不能是工廠、風景、商品這類照片
EXTRA_NOT_FOOD = re.compile(r"手機|殼|工廠|廠|風景|步道|旅遊|遊記|行程|聖誕|包裝|禮盒|招牌|菜單|價目|門口|老闆|店家|攤位|排隊")
EXTRA_OTHER_FORM = re.compile(r"三明治|吐司|漢堡|堡|便當|炒飯|炒麵|麵包|蛋糕|餅乾|濃湯|沙拉|披薩|冰淇淋|霜淇淋|雪糕|焗")


def extra_title_ok(title: str, names: list[str], other_names: list[str]) -> bool:
    """補的照片：標題扣掉本道料理名稱後，不能再出現別道料理名稱、別種吃法或非食物字樣，也不能太長。"""
    if not title or len(title) > 60 or EXTRA_NOT_FOOD.search(title) or re.search(r"(店|攤子|攤)(\.\w+)?$", title.strip()):
        return False
    t = re.sub(r"\s+", "", title)
    for n in sorted(names, key=len, reverse=True):
        t = t.replace(_n(n), "").replace(n, "")
    if EXTRA_OTHER_FORM.search(t):
        return False
    return not any(w in t for w in other_names if not any(w in n for n in names))


def _other_names(dishes: list[dict], me: str) -> list[str]:
    return sorted({x for d in dishes if d["id"] != me for x in [d["name"]] + [a for a in d["aliases"].split("、") if a] if len(x) >= 2},
                  key=len, reverse=True)


def fetch_extra(target: int | None = None, retry_days: int = 30) -> dict:
    """照片少於 target 張的料理，到維基共享資源與 Openverse 多找幾張（同樣的檔名／標題檢查），寫進 wiki_extra.json。
    找過但還是不夠的料理，retry_days 天內不再重找。"""
    import datetime as dt
    target = target or config.PHOTO_TARGET
    s = _session()
    extra = json.loads(EXTRA.read_text(encoding="utf-8")) if EXTRA.exists() else {}
    tried = extra.pop("_tried", {})
    main = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    gal_p = config.ROOT / "docs" / "data" / "gallery.json"
    gallery = json.loads(gal_p.read_text(encoding="utf-8")) if gal_p.exists() else {}
    today = dt.date.today()
    with open(config.SEED_DIR / "dishes.csv", encoding="utf-8") as f:
        dishes = list(csv.DictReader(f))
    added = searched = 0
    ov_ok = True
    # 已經補過的照片也用同樣的標題檢查重新過濾一次
    pruned = 0
    for k in list(extra):
        dd = next((x for x in dishes if x["id"] == k), None)
        if dd is None:
            extra.pop(k); continue
        nm = [dd["name"]] + [a for a in dd["aliases"].split("、") if a]
        others = _other_names(dishes, k)
        keep = [w for w in extra[k] if extra_title_ok(w.get("file", ""), nm, others)]
        pruned += len(extra[k]) - len(keep)
        if keep:
            extra[k] = keep
        else:
            extra.pop(k)
    for d in dishes:
        have = len(gallery.get(d["id"], []))
        if have >= target:
            continue
        last = tried.get(d["id"])
        if last and (today - dt.date.fromisoformat(last)).days < retry_days:
            continue
        searched += 1
        names = [d["name"]] + [a for a in d["aliases"].split("、") if a]
        used = {g.get("url") for g in gallery.get(d["id"], [])} | {(main.get(d["id"]) or {}).get("url")} | {x["url"] for x in extra.get(d["id"], [])}
        need = target - have
        others = _other_names(dishes, d["id"])
        got: list[dict] = []
        for q in names[:3]:
            for fname in commons_search_all(s, q, names, need * 2):
                info = file_info(s, fname)
                if info and info["url"] and info["url"] not in used and extra_title_ok(fname, names, others):
                    used.add(info["url"])
                    got.append({"file": fname, "page": info["file_page"], "via": "commons", "source": "維基共享資源", **info})
                if len(got) >= need:
                    break
            if len(got) >= need:
                break
        searched_all = True
        if len(got) < need:
            ov = openverse_search_all(s, names, need * 2) if ov_ok else None
            if ov is None:
                ov_ok = False
                searched_all = False   # Openverse 沒查到（次數上限或拒絕），下次再試
            else:
                got += [x for x in ov if x["url"] not in used and extra_title_ok(x["file"], names, others)][: need - len(got)]
        if got:
            extra.setdefault(d["id"], []).extend({"name": d["name"], **x} for x in got)
            added += len(got)
            print(f"{d['id']} {d['name']}：原有 {have} 張，補 {len(got)} 張")
        if searched_all:
            tried[d["id"]] = today.isoformat()
    EXTRA.write_text(json.dumps({**extra, "_tried": tried}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"searched": searched, "added": added, "pruned": pruned, "dishes_with_extra": len(extra)}
