"""食譜爬蟲：依料理名稱到各食譜網站搜尋，抓取食譜頁的 schema.org Recipe（JSON-LD）。

使用前請確認各網站的使用條款與 robots.txt。本模組會：
- 先讀 robots.txt，被禁止的路徑一律跳過；
- 同一網站兩次請求至少間隔 config.CRAWL_DELAY_SEC 秒；
- 把原始 HTML 存在 data/raw/，重跑時直接讀快取，不重複請求。
收集到的內容僅供課程研究，介面上會標示來源與作者並連回原始頁面。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
import urllib.robotparser
from dataclasses import dataclass, field
from pathlib import Path

from . import config

try:
    import requests
except ImportError:  # 只在真的要爬時才需要
    requests = None


@dataclass
class Source:
    key: str
    base: str
    search_url: str                 # {q} 會換成料理名稱
    recipe_link: str                # 從搜尋結果找食譜網址的 regex
    enabled: bool = True


SOURCES = [
    # 愛料理的 robots.txt 不允許爬 /search/，所以預設關閉（爬蟲本身也會檢查 robots.txt）
    Source("icook", "https://icook.tw", "https://icook.tw/search/{q}/", r'href="(/recipes/\d+)"', enabled=False),
    Source("cookpad", "https://cookpad.com", "https://cookpad.com/tw/%E6%90%9C%E5%B0%8B/{q}", r'href="(/tw/(?:%E9%A3%9F%E8%AD%9C|食譜)/\d+[^"?#]*)"'),
]


@dataclass
class RawRecipe:
    source: str
    url: str
    title: str = ""
    author: str = ""
    servings: str = ""
    total_time: str = ""
    description: str = ""
    ingredients: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)


class Fetcher:
    def __init__(self, cache_dir: Path = config.RAW_DIR, delay: float = config.CRAWL_DELAY_SEC):
        if requests is None:
            raise RuntimeError("請先 pip install requests")
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.delay = delay
        self.last: dict[str, float] = {}
        self.robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self.http = requests.Session()
        self.http.headers["User-Agent"] = config.USER_AGENT
        self.last_status: int | None = None   # 上一次 get 的 HTTP 狀態（快取算 200；連線失敗、robots 擋掉是 None）

    def allowed(self, url: str) -> bool:
        host = urllib.parse.urlsplit(url)
        root = f"{host.scheme}://{host.netloc}"
        if root not in self.robots:
            rp = urllib.robotparser.RobotFileParser(root + "/robots.txt")
            try:
                rp.read()
            except Exception:
                rp = None
            self.robots[root] = rp
        rp = self.robots[root]
        return True if rp is None else rp.can_fetch(config.USER_AGENT, url)

    def get(self, url: str, fresh: bool = False) -> str | None:
        """fresh=True 時不用快取（每日更新時，搜尋結果頁要重抓才看得到新食譜）。"""
        key = hashlib.sha1(url.encode()).hexdigest()
        path = self.cache_dir / f"{key}.html"
        self.last_status = None
        if path.exists() and not fresh:
            self.last_status = 200
            return path.read_text(encoding="utf-8", errors="ignore")
        if not self.allowed(url):
            print(f"[robots] 跳過 {url}")
            return None
        host = urllib.parse.urlsplit(url).netloc
        wait = self.delay - (time.time() - self.last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self.last[host] = time.time()
        try:
            r = self.http.get(url, timeout=20)
        except requests.RequestException as e:
            print(f"[error] {url}: {e}")
            return None
        self.last_status = r.status_code
        if r.status_code != 200:
            print(f"[{r.status_code}] {url}")
            return None
        path.write_text(r.text, encoding="utf-8")
        return r.text


def _as_list(x) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _text(x) -> str:
    import html
    if isinstance(x, dict):
        x = x.get("text") or x.get("name") or ""
    return html.unescape(str(x or ""))


def parse_jsonld(html: str, source: str, url: str) -> RawRecipe | None:
    """從頁面的 <script type="application/ld+json"> 找 @type=Recipe。"""
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        nodes = []
        for d in _as_list(data):
            nodes += _as_list(d.get("@graph")) if isinstance(d, dict) and "@graph" in d else [d]
        for n in nodes:
            if not isinstance(n, dict):
                continue
            types = _as_list(n.get("@type"))
            if "Recipe" not in types:
                continue
            steps: list[str] = []
            for s in _as_list(n.get("recipeInstructions")):
                if isinstance(s, dict) and s.get("@type") == "HowToSection":
                    steps += [_text(x) for x in _as_list(s.get("itemListElement"))]
                else:
                    steps.append(_text(s))
            author = ", ".join(_text(a) for a in _as_list(n.get("author")))
            imgs = [i if isinstance(i, str) else i.get("url", "") for i in _as_list(n.get("image"))]
            return RawRecipe(
                source=source, url=url, title=_text(n.get("name")), author=author,
                servings=" ".join(map(str, _as_list(n.get("recipeYield")))),
                total_time=str(n.get("totalTime") or n.get("cookTime") or ""),
                description=_text(n.get("description")),
                ingredients=[_text(i) for i in _as_list(n.get("recipeIngredient"))],
                steps=[s.strip() for s in steps if s and s.strip()],
                images=[i for i in imgs if i],
            )
    return None


def search_links(f: Fetcher, src: Source, query: str, limit: int, fresh: bool = False) -> list[str]:
    html = f.get(src.search_url.format(q=urllib.parse.quote(query)), fresh=fresh)
    if not html:
        return []
    out = []
    for path in re.findall(src.recipe_link, html):
        u = urllib.parse.urljoin(src.base, path)
        if u not in out:
            out.append(u)
        if len(out) >= limit:
            break
    return out


def crawl_source(f: Fetcher, src: Source, name: str, aliases: list[str], per_source: int, fresh: bool = False,
                 category: str | None = None) -> list[RawRecipe]:
    """用料理名（和前兩個別名）搜尋，逐一打開搜尋結果，只留標題對得上料理的食譜。
    搜尋結果前面常混著只沾到一兩個字的食譜（搜「豬油拌飯」先出現「麻油豬湯飯」），
    所以會往後多看幾份，最多打開 per_source × CRAWL_FETCH_FACTOR 份。"""
    from .analysis import title_relevant
    links: list[str] = []
    for q in [name] + aliases[:2]:
        links += [u for u in search_links(f, src, q, per_source * 5, fresh) if u not in links]
    got, opened = [], 0
    for u in links:
        if len(got) >= per_source or opened >= per_source * config.CRAWL_FETCH_FACTOR:
            break
        opened += 1
        html = f.get(u)
        r = parse_jsonld(html, src.key, u) if html else None
        if r and r.ingredients and title_relevant(r.title, name, aliases, category):
            got.append(r)
    return got


_fetchers: dict[str, Fetcher] = {}


def crawl_dish(_f: Fetcher | None, name: str, aliases: list[str], per_source: int, fresh: bool = False,
               category: str | None = None) -> list[RawRecipe]:
    """各網站同時進行（每個網站各自限速），同一網站內仍依序請求。"""
    from concurrent.futures import ThreadPoolExecutor
    srcs = [s for s in SOURCES if s.enabled]
    for s in srcs:
        _fetchers.setdefault(s.key, Fetcher())
    with ThreadPoolExecutor(len(srcs)) as ex:
        parts = ex.map(lambda s: crawl_source(_fetchers[s.key], s, name, aliases, per_source, fresh, category), srcs)
    return [r for p in parts for r in p]
