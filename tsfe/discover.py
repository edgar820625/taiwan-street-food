"""每日找新料理，整理成 Pull Request 讓人審核（審核通過、Merge 後才會進正式清單）。

流程：
1. 候選來源：中文維基百科
   - 用搜尋找出台灣料理相關分類（臺灣小吃、臺灣菜、客家菜…），收集分類（含一層子分類）裡的條目
   - 「臺灣小吃」「臺灣菜」等條目內文連到的條目
   條目名稱一律轉成台灣正體（OpenCC s2twp），避免出現簡體字
2. 篩選：
   - 不能跟清單裡的名稱、別名重複，也不能是現有料理的變形（例如「古早味滷肉飯」）
   - 不能是食材、店家、地名或節慶
   - Cookpad 至少搜得到 3 份食譜，且至少 2 份的標題含有這個名稱（確認搜到的是這道菜）
   - 以前提議過的不再提議（data/seed/discover_log.csv，刪掉那列就會重新提議）
   - 檢查過但沒通過的候選記在 data/seed/discover_rejected.csv，RETRY_DAYS 天內不再檢查，
     這樣每次才會往後找新的候選，不會一直卡在同一批（Cookpad 連不上這類暫時失敗不記）
3. 自動補欄位：
   - 主要食材：爬到的食譜裡，出現在一半以上食譜的食材（最多 5 種）
   - 分類：先看名稱字尾（湯、麵、飯、粿…），否則沿用食材最接近的既有料理
   - 地區：從維基條目摘要找縣市或族群名，找不到填「全台」
   - 別名：維基的重新導向名稱
4. 輸出 data/discover/proposal.json 與 PR 說明；由 workflow 開 PR。

  python -m tsfe discover --max 5
"""
from __future__ import annotations

import csv
import json
import re
from datetime import date, timedelta

from . import config
from .crawl import SOURCES, Fetcher, crawl_source, search_links
from .ingredients import parse_line
from .lexicon import load, norm

API = "https://zh.wikipedia.org/w/api.php"
CATEGORY_SEARCH = ["臺灣 小吃", "臺灣 菜餚", "台灣 料理", "臺灣 飲食", "臺灣 甜品", "臺灣 飲料", "臺灣 糕點", "客家 菜", "原住民 飲食"]
CATEGORY_OK = re.compile(r"(臺灣|台灣|客家|原住民|閩南).*(小吃|菜|料理|飲食|食品|甜|點心|糕|餅|飲料|茶|湯|麵|飯)")
CATEGORY_BAD = re.compile(r"(業|公司|品牌|店|事件|文化|史|酒精)")   # 食品業、飲料公司、手搖茶品牌、食安事件…
LINK_PAGES = ["臺灣小吃", "臺灣菜", "台灣夜市", "辦桌", "客家菜"]
REJECT = re.compile(r"(店|館|餐廳|夜市|市場|公司|品牌|集團|節|祭|文化|列表|歷史|協會|街|老街|料理$|飲食$|菜系|產業|小吃$|^.{1,2}菜$)")
REGIONS = ["基隆", "台北", "新北", "桃園", "新竹", "苗栗", "台中", "彰化", "南投", "雲林", "嘉義", "台南", "高雄", "屏東",
           "宜蘭", "花蓮", "台東", "澎湖", "金門", "馬祖", "蘭嶼", "客家", "原住民", "眷村"]
SUFFIX_CATEGORY = [("羹", "羹湯類"), ("湯", "羹湯類"), ("粥", "粥類"), ("麵線", "麵食類"), ("麵", "麵食類"), ("米粉", "麵食類"),
                   ("飯", "飯類"), ("粽", "飯類"), ("粿", "粿類"), ("糕", "糕餅類"), ("酥", "糕餅類"), ("餅", "煎餅包類"),
                   ("包", "煎餅包類"), ("冰", "甜品冰品類"), ("茶", "飲品類"), ("汁", "飲品類"), ("鍋", "鍋物類"), ("爐", "鍋物類")]
LOG = config.SEED_DIR / "discover_log.csv"
REJECTED = config.SEED_DIR / "discover_rejected.csv"
RETRY_DAYS = 30   # 沒通過的候選隔多久再檢查一次（Cookpad 之後可能有人上傳食譜）
OUT_DIR = config.DATA / "discover"


def _api(s, **params):
    params.update(format="json", formatversion=2)
    r = s.get(API, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


try:
    from opencc import OpenCC
    _cc = OpenCC("s2twp")
    to_tw = _cc.convert
except Exception:  # 沒裝 opencc 時不轉
    def to_tw(x: str) -> str:
        return x


def find_categories(s) -> list[str]:
    cats = []
    for q in CATEGORY_SEARCH:
        try:
            data = _api(s, action="query", list="search", srsearch=q, srnamespace=14, srlimit=30)
        except Exception as e:
            print("[wiki]", q, e)
            continue
        for h in data.get("query", {}).get("search", []):
            t = h["title"]
            if CATEGORY_OK.search(to_tw(t)) and not CATEGORY_BAD.search(to_tw(t)) and t not in cats:
                cats.append(t)
    print("找到分類：", "、".join(cats))
    return cats


def wiki_candidates(s) -> dict[str, str]:
    """{條目名稱（原始標題）: 來源}，來自分類（含一層子分類）與幾個總覽條目的連結。"""
    out: dict[str, str] = {}
    queue = [(c, 0) for c in find_categories(s)]
    seen = set()
    while queue:
        cat, depth = queue.pop(0)
        if cat in seen:
            continue
        seen.add(cat)
        cont = {}
        while True:
            try:
                data = _api(s, action="query", list="categorymembers", cmtitle=cat, cmlimit=500, cmtype="page|subcat", **cont)
            except Exception as e:
                print("[wiki]", cat, e)
                break
            for m in data.get("query", {}).get("categorymembers", []):
                if m["ns"] == 14 and depth < 1 and CATEGORY_OK.search(to_tw(m["title"])) and not CATEGORY_BAD.search(to_tw(m["title"])):
                    queue.append((m["title"], depth + 1))
                elif m["ns"] == 0:
                    out.setdefault(m["title"], to_tw(cat))
            if "continue" not in data:
                break
            cont = data["continue"]
    for page in LINK_PAGES:
        try:
            data = _api(s, action="query", titles=page, prop="links", plnamespace=0, pllimit=500, redirects=1)
        except Exception as e:
            print("[wiki]", page, e)
            continue
        for p in data.get("query", {}).get("pages", []):
            for l in p.get("links", []):
                out.setdefault(l["title"], f"條目「{page}」的連結")
    return out


def wiki_details(s, title: str) -> dict:
    try:
        data = _api(s, action="query", titles=title, prop="extracts|redirects|categories", exintro=1, explaintext=1,
                    rdlimit=20, cllimit=50, variant="zh-tw", redirects=1)
    except Exception:
        return {}
    p = (data.get("query", {}).get("pages") or [{}])[0]
    return {"extract": p.get("extract", "")[:600], "aliases": [r["title"] for r in p.get("redirects", [])],
            "categories": [c["title"] for c in p.get("categories", [])],
            "url": "https://zh.wikipedia.org/wiki/" + title.replace(" ", "_")}


def load_existing():
    with open(config.SEED_DIR / "dishes.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    names = set()
    for r in rows:
        names.add(norm(r["name"]))
        names |= {norm(a) for a in r["aliases"].split("、") if a}
    return rows, names


def _one_insert(short: str, long: str) -> bool:
    """long 是不是 short 中間多插一個字（如「虱目魚肚粥」對「虱目魚粥」）。"""
    if len(long) != len(short) + 1:
        return False
    i = 0
    while i < len(short) and short[i] == long[i]:
        i += 1
    return short[i:] == long[i + 1:]


def is_variant(name: str, existing: set[str]) -> bool:
    """已有的料理（含別名）：完全相同、包含已有名稱，或只多一個字的近似名稱，都算同一道。"""
    n = norm(name)
    return n in existing or any(len(e) >= 2 and e in n for e in existing) or any(len(e) >= 3 and _one_insert(e, n) for e in existing)


def clean_alias(a: str) -> str:
    """維基的重新導向名稱：轉正體、去掉「(食品)」這類括號說明、統一異體字。"""
    return norm(to_tw(re.sub(r"\s*[（(].*?[)）]\s*", "", a)))


def logged() -> set[str]:
    if not LOG.exists():
        return set()
    with open(LOG, encoding="utf-8") as f:
        return {norm(r["name"]) for r in csv.DictReader(f)}


def recent_rejects(today: date | None = None) -> set[str]:
    """RETRY_DAYS 天內檢查過、沒通過的候選名稱。"""
    if not REJECTED.exists():
        return set()
    cutoff = (today or date.today()) - timedelta(days=RETRY_DAYS)
    with open(REJECTED, encoding="utf-8") as f:
        return {norm(r["name"]) for r in csv.DictReader(f) if date.fromisoformat(r["date"]) > cutoff}


def write_rejects(result: dict, today: date | None = None) -> int:
    """把這次沒通過的候選寫進 discover_rejected.csv（每個名稱只留最新一筆）。回傳這次記下的數量。"""
    new = result.get("rejected", [])
    if not new:
        return 0
    rows: dict[str, dict] = {}
    if REJECTED.exists():
        with open(REJECTED, encoding="utf-8") as f:
            rows = {r["name"]: r for r in csv.DictReader(f)}
    d = (today or date.today()).isoformat()
    for r in new:
        rows.pop(r["name"], None)   # 重新檢查過的移到最後
        rows[r["name"]] = {"date": d, "name": r["name"], "reason": r["reason"]}
    with open(REJECTED, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["date", "name", "reason"])
        w.writeheader()
        w.writerows(rows.values())
    return len(new)


METHOD_CATEGORY = [("炸", "炸物類"), ("酥", "炸物類"), ("炒", "台菜熱炒類"), ("滷", "滷味小菜類"), ("烤", "滷味小菜類"), ("涼拌", "滷味小菜類")]


def guess_category(name: str, core: list[str], rows: list[dict]) -> tuple[str, str]:
    if "糖" in norm(name) and "糖醋" not in norm(name):   # 椪糖、糖不甩、龍鬚糖…（糖醋排骨不算）
        return "甜品冰品類", "名稱有「糖」"
    for w, cat in METHOD_CATEGORY:
        if norm(name).startswith(w):
            return cat, f"名稱開頭「{w}」"
    for suf, cat in SUFFIX_CATEGORY:
        if norm(name).endswith(suf):
            return cat, f"名稱字尾「{suf}」"
    best, why = None, ""
    cs = set(core)
    for r in rows:
        rs = set(r["ingredients"].split("、"))
        j = len(cs & rs) / (len(cs | rs) or 1)
        if best is None or j > best[0]:
            best, why = (j, r["category"]), f"食材最接近「{r['name']}」"
    return (best[1], why) if best and best[0] > 0 else ("台菜熱炒類", "無法判斷，預設")


def discover(max_new: int = 5, max_check: int = 60) -> dict:
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = config.USER_AGENT
    lx = load()
    rows, existing = load_existing()
    done = logged() | recent_rejects()
    cands = wiki_candidates(s)
    print(f"維基候選 {len(cands)} 個")
    src = next(x for x in SOURCES if x.enabled)
    f = Fetcher()
    proposals, rejected, checked = [], [], 0

    def reject(name: str, reason: str):
        # 搜尋頁回 200（搜到太少）或 404（Cookpad 搜不到時回 404）才算真的沒通過；
        # 連線失敗、被擋、5xx 這類暫時問題不記，下次再試
        if reason != "搜到的食譜數不足" or f.last_status in (200, 404):
            rejected.append({"name": name, "reason": reason})
    for title, cat in cands.items():
        name = norm(to_tw(re.sub(r"\s*[（(].*?[)）]\s*", "", title).strip()))   # 轉正體並統一異體字（蝨→虱）
        n = norm(name)
        if (len(n) < 2 or len(n) > 8 or not re.fullmatch(r"[一-鿿A-Za-z0-9]+", n) or REJECT.search(n)
                or n in done or is_variant(n, existing) or lx.canon(n) == n):
            continue
        if checked >= max_check or len(proposals) >= max_new:
            break
        checked += 1
        links = search_links(f, src, name, 6)
        if len(links) < 3:
            reject(name, "搜到的食譜數不足")
            continue
        recs = crawl_source(f, src, name, [], 6)
        if sum(1 for r in recs if n in norm(to_tw(r.title))) < 2:   # 搜到的食譜標題要真的是這道菜
            reject(name, "食譜標題對不上這道菜")
            continue
        cnt: dict[str, int] = {}
        for r in recs:
            for ing in {p.name for p in (parse_line(x, lx) for x in r.ingredients) if p.name}:
                cnt[ing] = cnt.get(ing, 0) + 1
        ranked = [k for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]) if v / len(recs) >= config.CORE_RATIO]
        core = [k for k in ranked if k not in config.PANTRY][:5]
        if len(core) < 2:   # 像椪糖這種主角就是糖的料理，常備調料也要列進主要食材
            core += [k for k in ranked if k in config.PANTRY and k != "水"][: 2 - len(core)]
        if not core:
            reject(name, "找不到主要食材")
            continue
        det = wiki_details(s, title)
        region = next((r for r in REGIONS if r in norm(det.get("extract", ""))), "全台")
        category, why = guess_category(name, core, rows)
        aliases = []
        for a in map(clean_alias, det.get("aliases", [])):
            if a and a != n and a not in aliases and not is_variant(a, existing) and re.fullmatch(r"[一-鿿A-Za-z0-9]+", a):
                aliases.append(a)
        aliases = aliases[:3]
        proposals.append({"name": name, "category": category, "category_why": why, "ingredients": "、".join(core),
                          "aliases": "、".join(aliases), "region": region, "scope": "台灣小吃", "wiki": det.get("url"),
                          "source_category": cat, "recipes": len(links), "sample": [r.url for r in recs[:3]]})
        existing.add(n)
        print("提議：", name, category, core)
    print(f"檢查 {checked} 個，提議 {len(proposals)} 道，沒通過 {len(rejected)} 個")
    return {"candidates": len(cands), "checked": checked, "proposals": proposals, "rejected": rejected}


def write_proposal(result: dict) -> int:
    """把提議寫進 dishes.csv（接在最後）、discover_log.csv，並產生 PR 說明。回傳新增數。"""
    props = result["proposals"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if not props:
        return 0
    path = config.SEED_DIR / "dishes.csv"
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    last = max(int(r["id"][1:]) for r in rows)
    with open(path, "a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        for i, p in enumerate(props, 1):
            p["id"] = f"D{last + i:03d}"
            w.writerow([p["id"], p["name"], p["category"], p["ingredients"], p["aliases"], p["region"], p["scope"]])
    new_log = not LOG.exists()
    with open(LOG, "a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_log:
            w.writerow(["date", "name", "id", "source"])
        for p in props:
            w.writerow([date.today().isoformat(), p["name"], p["id"], p["source_category"]])
    lines = [f"排程每日找新料理：這次提議 {len(props)} 道（檢查了 {result['checked']} 個維基候選）。",
             "", "**請確認下表的分類、地區、主要食材**。可以直接在這個 PR 的 Files changed 裡編輯 `data/seed/dishes.csv`；"
             "不要的料理就刪掉那一列。按 Merge 後，隔天的資料管線就會爬它們的食譜並更新網站。",
             "關閉這個 PR（不 Merge）也沒關係：這些料理已記錄在 `data/seed/discover_log.csv`，之後不會再被提議。", "",
             "| 編號 | 名稱 | 分類（依據） | 主要食材 | 別名 | 地區 | Cookpad 食譜數 | 參考 |", "|---|---|---|---|---|---|---|---|"]
    for p in props:
        sample = " ".join(f"[{i + 1}]({u})" for i, u in enumerate(p["sample"]))
        lines.append(f"| {p['id']} | {p['name']} | {p['category']}（{p['category_why']}） | {p['ingredients']} | {p['aliases'] or '—'} | "
                     f"{p['region']} | {p['recipes']}+ | [維基]({p['wiki']}) {sample} |")
    (OUT_DIR / "pr_body.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUT_DIR / "proposal.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(props)
