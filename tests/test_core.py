from tsfe import analysis, nlqa
from tsfe.ingredients import parse_line, to_number
from tsfe.lexicon import load
from tsfe.search import Engine

lx = load()


def test_synonyms():
    assert lx.canon("蚵仔") == "牡蠣"
    assert lx.canon("番薯粉") == "地瓜粉"
    assert lx.canon("青蔥") == "蔥"
    assert lx.canon("珍珠") == "珍珠" and lx.canon("波霸") == "波霸"   # 大小粉圓分開
    assert "牡蠣" in lx.expand("海鮮")


def test_numbers_and_lines():
    assert to_number("2~3") == 2.5
    assert to_number("1/2") == 0.5
    assert to_number("兩") == 2
    p = parse_line("鮮蚵 300g", lx)
    assert p.name == "牡蠣" and p.grams == 300
    p = parse_line("雞蛋 2顆", lx)
    assert p.name == "雞蛋" and p.grams == 110
    p = parse_line("地瓜粉 3大匙", lx)
    assert p.unit == "大匙" and round(p.grams) == 27
    assert parse_line("蔥 少許", lx).qty is None


def test_nlqa_example():
    p = nlqa.parse("我想找一道適合兩個人吃、含有海鮮，而且製作時間不超過 30 分鐘的台灣料理。", lx)
    kinds = {(c.kind, c.hard) for c in p.conds}
    assert ("scope", True) in kinds and ("minutes", True) in kinds and ("servings", False) in kinds
    assert any(c.kind == "include" and "牡蠣" in c.value for c in p.conds)
    assert not any(c.kind == "flavor" for c in p.conds)   # 「海鮮」不該變成「鮮」


def test_nlqa_negation():
    p = nlqa.parse("不要辣的豬肉料理", lx)
    assert any(c.kind == "flavor_not" and c.value == "辣" for c in p.conds)
    assert any(c.kind == "include" and "豬肉" in c.value for c in p.conds)


def test_steps():
    m = analysis.step_meta("平底鍋熱油，中火煎 3 分鐘")
    assert m["heat"] == "中火" and m["tool"] == "平底鍋" and m["minutes"] == 3
    assert analysis.methods_of(["熱油鍋炸至金黃"]) == ["炸"]
    assert analysis.main_method(["煎", "炸"]) == "炸"
    assert analysis.parse_iso_duration("PT1H20M") == 80


def test_search_and_fridge():
    e = Engine()
    r = e.search("含有海鮮、30 分鐘內的台灣料理")
    assert r.results and all(x.scope == "台灣小吃" for x in r.results)
    f = e.fridge("蚵仔、雞蛋、番薯粉、小白菜")
    assert any(x["name"] == "蚵仔煎" for x in f["ready"])
    assert "蚵仔 → 牡蠣" in f["mapped"]


def test_title_relevant():
    from tsfe.analysis import title_relevant as t
    assert not t("麻油豬湯飯", "豬油拌飯")          # 只沾到一兩個字
    assert t("浮水虱目魚羹", "浮水魚羹")            # 中間多了字
    assert t("超簡單的蕃茄肉醬義大利麵", "番茄肉醬義大利麵")  # 異體字
    assert t("古早味肉燥飯", "滷肉飯", ["肉燥飯"])    # 別名


def test_crawl_source_skips_unrelated(monkeypatch):
    from tsfe import crawl
    titles = {f"u{i}": t for i, t in enumerate(["麻油豬湯飯", "麻油松板豬炒飯", "古早味豬油拌飯", "豬油拌飯", "滷肉飯"])}
    monkeypatch.setattr(crawl, "search_links", lambda f, src, q, limit, fresh=False: list(titles)[:limit])
    monkeypatch.setattr(crawl, "parse_jsonld", lambda html, key, u: crawl.RawRecipe(key, u, title=titles[u], ingredients=["白飯 1碗"]))

    class F:
        def get(self, u, fresh=False):
            return "<html>"
    got = crawl.crawl_source(F(), crawl.SOURCES[1], "豬油拌飯", [], 2)
    assert [r.title for r in got] == ["古早味豬油拌飯", "豬油拌飯"]


def test_openverse_requires_name_in_title(monkeypatch):
    from tsfe import wiki_images as w

    class R:
        status_code = 200
        def __init__(self, res): self.res = res
        def raise_for_status(self): pass
        def json(self): return {"results": self.res}

    class S:
        def get(self, url, params=None, timeout=None):
            return R([{"title": "Bubble tea shop", "url": "x", "width": 800, "height": 600},
                      {"title": "椰果奶茶 coconut jelly milk tea", "url": "https://live.staticflickr.com/a.jpg", "width": 800, "height": 600,
                       "creator": "someone", "license": "by-sa", "license_version": "2.0", "source": "flickr",
                       "foreign_landing_url": "https://www.flickr.com/photos/x/1"}])
    monkeypatch.setattr(w.time, "sleep", lambda s: None)
    hit = w.openverse_search(S(), ["椰果奶茶"])
    assert hit["url"].endswith("a.jpg") and hit["license"] == "CC BY-SA 2.0" and hit["source"] == "Openverse／flickr"


def test_snack_with_explicit_category_keeps_category():
    from tsfe.nlqa import parse
    kinds = [(c.kind, c.value) for c in parse("酥脆的炸物點心").conds]
    assert ("category", "炸物類") in kinds and not any(k == "category_any" for k, _ in kinds)
    assert any(k == "category_any" for k, _ in [(c.kind, c.value) for c in parse("甜甜的點心").conds])


def test_place_names_are_regions_not_ingredients():
    from tsfe.nlqa import parse
    c = [(x.kind, x.value) for x in parse("鹽水的意麵").conds]
    assert ("region", "台南") in c and not any(k == "include" and "鹽" in v for k, v in c)
    c = [(x.kind, x.value) for x in parse("加鹽水煮的蝦").conds]
    assert ("region", "台南") not in c
    from tsfe.analysis import auto_tags
    assert "鹹" not in auto_tags("鹽水意麵", ["意麵", "蔥"], "", ["煮"], region="台南")["flavor"]


def test_place_inside_ingredient_name():
    from tsfe.nlqa import parse
    c = [(x.kind, x.value) for x in parse("關廟麵可以做什麼").conds]
    assert ("include", ["麵條"]) in c and not any(k == "region" for k, _ in c)


def test_title_followed_by_other_dish():
    from tsfe.analysis import title_relevant as t
    assert not t("三杯鴨舌", "三杯鴨") and not t("三杯鴨血", "三杯鴨")
    assert not t("土魠魚羹麵", "土魠魚羹") and not t("麻油雞粥", "麻油雞")
    assert t("三杯雞腿", "三杯雞") and t("豆腐菇菇親子丼飯", "親子丼") and t("韓式雜菜粉絲", "韓式雜菜")
    assert t("超簡單三杯鴨", "三杯鴨") and t("三杯鴨（電鍋版）", "三杯鴨")


def test_scenes_and_methods():
    from tsfe.nlqa import parse
    k = lambda q: [(c.kind, c.text) for c in parse(q).conds]
    assert ("category_any", "情境：下飯菜") in k("適合配飯的下飯菜") and not any(t == "category" for t, _ in k("適合配飯的下飯菜"))
    assert ("category_any", "情境：夜市小吃") in k("夜市必吃小吃")
    assert ("category", "分類：炸物類") in k("酥脆的炸物點心") and ("category_any", "情境：點心") not in k("酥脆的炸物點心")
    assert ("include", "含 米（各種米）") in k("Q彈的米製點心")
    assert not any(t == "include" for t, _ in k("夏天消暑的冰品"))


def test_vegetarian_flavor_words():
    p = nlqa.parse("素食可以吃的小吃", lx)
    ex = [c for c in p.conds if c.kind == "exclude"]
    assert ex and ex[0].hard and "豬肉" in ex[0].value and "蝦" in ex[0].value and "雞蛋" not in ex[0].value
    veg = next(c for c in p.conds if c.kind == "veg_main")
    assert not veg.hard and nlqa.veg_share({"地瓜葉", "蒜頭"}, veg.value) == 1 and nlqa.veg_share({"糯米", "紅糟"}, veg.value) == 0
    p = nlqa.parse("麻辣重口味", lx)
    got = {(c.kind, c.value) for c in p.conds}
    assert {("flavor", "麻"), ("flavor", "辣"), ("intensity", "濃郁")} <= got
    p = nlqa.parse("酸酸甜甜的飲料", lx)
    assert any(c.kind == "category_any" and set(c.value) == {"飲品類", "手搖飲類"} for c in p.conds)
    p = nlqa.parse("不要辣、清淡的湯", lx)
    assert any(c.kind == "category" and c.value == "羹湯類" and c.hard for c in p.conds)


def test_clear_soup_is_light():
    assert analysis.auto_tags("蛤蜊湯", ["蛤蜊", "薑"], "煮滾加入蛤蜊", ["煮"], category="羹湯類")["intensity"] == ["清淡"]
    assert analysis.auto_tags("肉羹", ["豬肉", "太白粉"], "勾芡", ["煮"], category="羹湯類")["intensity"] != ["清淡"]


def test_minor_ingredient_and_variant_photo():
    from types import SimpleNamespace as N
    from tsfe.export_web import variant_title
    from tsfe.search import Dish
    d = Dish("X", "小籠包", "煎餅包類", "台灣小吃", "全台", [], ["豬肉", "泡麵"], {"豬肉"}, ratio={"豬肉": 1.0, "泡麵": 1 / 6})
    assert d.ing_weight("豬肉") == 1 and 0 < d.ing_weight("泡麵") < 0.3 and d.ing_weight("牛肉") == 0
    t = Dish("Y", "颱風麵", "麵食類", "台灣小吃", "全台", ["茄汁鯖魚泡麵"], ["麵條"], {"麵條"})
    assert t.ing_weight("泡麵") == 1   # 別名裡有
    assert d.ing_level("豬肉") == 2 and d.ing_level("泡麵") == 1 and t.ing_level("泡麵") == 2
    from tsfe import nlqa as _n
    c = _n.Cond("include", ["泡麵"], True, "含 泡麵")
    from tsfe.search import Engine
    assert Engine.check(d, c) is None and Engine.check(t, c) is True
    assert variant_title("泡麵灌湯小籠包", N(name="小籠包", aliases=[], core={"豬肉"}), lx)
    assert not variant_title("紅燒牛肉麵", N(name="牛肉麵", aliases=[], core={"牛肉", "麵條"}), lx)


def test_greens_query_and_new_dishes():
    p = nlqa.parse("炒青菜", lx)
    veg = next(c for c in p.conds if c.kind == "veg_main")
    assert "高麗菜" in veg.value and "空心菜" in veg.value and "蒜頭" not in veg.value
    assert lx.alias.get("芥蘭") == "芥藍" and lx.alias.get("樹子") == "破布子" and lx.group.get("蝦醬") == "調味料"


def test_fridge_aromatics():
    from tsfe.search import Engine
    e = Engine(None)
    assert "清炒小白菜" in [x["name"] for x in e.fridge("小白菜")["ready"]]
    assert "清炒小白菜" not in [x["name"] for x in e.fridge("小白菜", use_aromatics=False)["ready"]]


def test_drink_title_rejects_food():
    ta = analysis.title_relevant
    assert not ta("ㄚ曼達的廚房~珍珠奶茶烏龍麵", "烏龍拿鐵", ["烏龍奶茶"], "手搖飲類")
    assert not ta("3點1刻 紅烏龍拿鐵年糕麵包", "烏龍拿鐵", [], "手搖飲類")
    assert ta("烏龍奶茶/拿鐵", "烏龍拿鐵", ["烏龍奶茶"], "手搖飲類")
    assert ta("壓力鍋 仙草茶", "仙草茶", [], "飲品類") and ta("蛋白杏仁茶配湯圓", "杏仁茶", [], "飲品類")
    assert ta("古早味麵茶", "麵茶", [], "飲品類") and ta("小鮮肉酸梅湯", "酸梅湯", [], "飲品類")
    assert not ta("金桔檸檬烤魚", "金桔檸檬", [], "手搖飲類") and not ta("冰糖杏仁茶凍", "杏仁茶", [], "飲品類")
    assert ta("紅烏龍拿鐵年糕麵包", "烏龍拿鐵")   # 非飲料不套用（沒給分類）


def test_mislabel_title_and_extra_photos(monkeypatch):
    from tsfe.export_web import other_food_in_title
    names = ["香腸炒飯", "炒飯", "香腸", "芋圓", "紅豆湯", "三明治"]
    assert other_food_in_title("香腸炒飯｜家常幸福好滋味", ["香腸"], names)
    assert other_food_in_title("炸排骨吐司四季豆洋蔥三明治", ["炸四季豆"], names)
    assert not other_food_in_title("古早味香腸", ["香腸"], names)
    assert not other_food_in_title("店小二滷豆乾佐辣椒醬", ["滷豆乾"], names)   # 醬不算別道菜

    from tsfe import wiki_images as wi
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"results": [
                {"title": "竹塹餅", "url": "https://x/1.jpg", "width": 800, "height": 600, "license": "by", "license_version": "2.0", "creator": "A"},
                {"title": "竹塹餅水彩畫", "url": "https://x/2.jpg", "width": 800, "height": 600, "license": "by"},
                {"title": "新竹竹塹餅", "url": "https://x/3.jpg", "width": 800, "height": 600, "license": "cc0"},
                {"title": "竹塹餅", "url": "https://x/4.jpg", "width": 100, "height": 100, "license": "cc0"}]}
    class S:
        def get(self, *a, **k): return R()
    monkeypatch.setattr(wi.time, "sleep", lambda s: None)
    got = wi.openverse_search_all(S(), ["竹塹餅"], 4)
    assert [g["url"] for g in got] == ["https://x/1.jpg", "https://x/3.jpg"] and got[0]["license"] == "CC BY 2.0"


def test_extra_title_ok():
    from tsfe.wiki_images import extra_title_ok
    others = ["肉圓", "豆包", "冰淇淋", "炒飯"]
    assert extra_title_ok("新竹鴨香飯", ["新竹鴨香飯"], others)
    assert extra_title_ok("熱呼呼的清真羊肉火鍋 Halal certificated lamb HOT steamboat!", ["清真羊肉火鍋"], others)
    assert not extra_title_ok("麥當勞板烤米香堡石鍋拌飯口味", ["米香"], others)
    assert not extra_title_ok("肉圓、豆包、貓鼠麵_12", ["貓鼠麵"], others)
    assert not extra_title_ok("20080518金門聖祖貢糖廠 - 7", ["金門貢糖", "貢糖"], others)
    assert not extra_title_ok("花蓮扁食店", ["花蓮扁食"], others)


def test_photo_classifier():
    """照片分類層：合成資料上 LDA 要比亂猜好很多；英文描述有用時交叉驗證會選它，沒用時權重是 0。"""
    import numpy as np
    from tsfe import photoclf
    rng = np.random.default_rng(0)
    C, d, n = 30, 32, 6
    shared = rng.normal(size=(4, d)) * 3          # 所有料理共有的變動方向（碗盤、光線）
    mu = rng.normal(size=(C, d))
    y = np.repeat(np.arange(C), n)
    P = mu[y] + rng.normal(size=(len(y), 4)) @ shared + rng.normal(size=(len(y), d)) * 0.6
    P /= np.linalg.norm(P, axis=1, keepdims=True)
    query = np.ones(len(y), bool)
    cv = photoclf.cross_validate(P, y, C, query, None, k=3, shrinks=[0.3, 0.7], text_ws=[0.0])
    assert cv["best"]["stats"]["Top-1"] > 0.5 and cv["best"]["text_w"] == 0.0
    base = photoclf.baseline_cv(P, y, C, query, k=3)
    assert cv["best"]["stats"]["MRR"] >= base["MRR"]
    good = mu / np.linalg.norm(mu, axis=1, keepdims=True)                   # 描述和料理真的對得上
    noise = rng.normal(size=(C, d)); noise /= np.linalg.norm(noise, axis=1, keepdims=True)
    assert photoclf.cross_validate(P, y, C, query, good, k=3, shrinks=[0.7], text_ws=[0.0, 0.05, 0.1])["best"]["text_w"] > 0
    assert photoclf.cross_validate(P, y, C, query, noise, k=3, shrinks=[0.7], text_ws=[0.0, 0.05, 0.1])["best"]["text_w"] == 0.0
    m = photoclf.fit(P, y, C, 0.7)
    assert m["W"].shape == (C, d) and np.isfinite(m["b"]).all()


# ---------------- 份量換算（改寫自 tw_street_food_re 的換算表） ----------------
def test_portion_conversion():
    p = parse_line("帶皮豬五花肉 500 G", lx)            # 大寫單位
    assert p.name == "豬五花肉" and p.grams == 500 and p.basis == "weight"
    assert parse_line("A菜 1把", lx).name == "A菜"     # 大寫字母是名稱的一部分時不能轉小寫
    assert round(parse_line("醬油 2t", lx).grams, 1) == 11.5   # t 是小匙、T 是大匙
    assert parse_line("蔥 1T", lx).unit == "大匙"
    assert parse_line("鹽 1+1/2茶匙", lx).qty == 1.5
    assert parse_line("米 1又1/2杯", lx).qty == 1.5
    assert parse_line("雞蛋 兩顆半", lx).grams == 137.5
    assert parse_line("豬肉 300", lx).grams == 300      # 沒寫單位的大數字是克
    p = parse_line("火燒蝦仁1包（150克）", lx)            # 括號裡的重量優先
    assert p.grams == 150 and p.basis == "weight"
    assert parse_line("洋蔥 1小顆", lx).grams < parse_line("洋蔥 1顆", lx).grams   # 大小修飾
    assert parse_line("大匙測試 鹽 1大匙", lx).unit == "大匙"   # 「大匙」是單位，不是「大」＋「匙」
    assert parse_line("雞腿肉 2塊", lx).grams == 500    # 本專案原有的單位重優先


def test_portion_density_and_vague():
    assert round(parse_line("白胡椒粉 1小匙", lx).grams, 1) == 3.0   # 香料密度 0.6
    assert round(parse_line("番茄醬 1 大匙", lx).grams, 1) == 16.5   # 原文是醬：用醬料的密度
    p = parse_line("油 適量", lx)                       # 調味料、油的「適量」給預設值並標示
    assert p.grams == 10 and p.basis == "vague"
    assert parse_line("白胡椒粉（適量）", lx).basis == "vague"
    p = parse_line("豬五花肉 適量", lx)                   # 主要食材寫適量：不給克數，不讓營養可信度被高估
    assert p.name == "豬五花肉" and p.grams is None
    assert parse_line("水 適量", lx).grams is None
    assert parse_line("沙拉油 1鍋", lx).grams is None   # 一鍋油不猜


# ---------------- 營養：纖維、鈉、炸油、份數 ----------------
def test_nutrition_fiber_sodium_and_fry_oil():
    from tsfe import nutrition
    table = {"雞肉": {"kcal": 200, "protein": 18, "fat": 14, "carb": 0, "fiber": 0, "sodium": 70},
             "地瓜粉": {"kcal": 350, "protein": 0, "fat": 0, "carb": 86, "fiber": 1, "sodium": 10},
             "食用油": {"kcal": 884, "protein": 0, "fat": 100, "carb": 0, "fiber": 0, "sodium": 0}}
    items = [("雞肉", 400), ("地瓜粉", 100), ("食用油", 460)]
    fried = nutrition.recipe_nutrition(items, 2, True, table)
    assert fried["sodium"] == round((400 * 0.7 + 100 * 0.1) / 2, 1) and fried["fiber"] == 0.5
    oil = 500 * 0.10 * 8.84   # 炸油不整鍋計入，只算吸油
    assert abs(fried["kcal"] - (800 + 350 + oil) / 2) < 1
    not_fried = nutrition.recipe_nutrition(items, 2, False, table)
    assert not_fried["kcal"] > fried["kcal"] * 1.5   # 不是炸物時，油照實計入
    # 一大鍋寫 1 人份：每人份超過上限時依總重重估份數
    big = nutrition.recipe_nutrition([("雞肉", 1400)], 1, False, table)
    assert big["kcal"] < 2800


def test_schema_migration(tmp_path):
    import sqlite3
    from tsfe import db
    con = sqlite3.connect(tmp_path / "old.sqlite")
    con.executescript("CREATE TABLE recipe_ingredient (id INTEGER PRIMARY KEY, recipe_id INTEGER, raw TEXT, name TEXT, qty REAL, unit TEXT, grams REAL, is_optional INTEGER);"
                      "CREATE TABLE dish_nutrition (dish_id TEXT PRIMARY KEY, kcal REAL, protein REAL, fat REAL, carb REAL, confidence TEXT, n_recipes INTEGER);")
    db.init(con)
    assert "basis" in {r[1] for r in con.execute("PRAGMA table_info(recipe_ingredient)")}
    assert {"fiber", "sodium"} <= {r[1] for r in con.execute("PRAGMA table_info(dish_nutrition)")}
    assert con.execute("SELECT count(*) FROM recipe_equipment").fetchone()[0] == 0


# ---------------- 廚具（改寫自 tw_street_food_re） ----------------
def test_equipment_of():
    eq = analysis.equipment_of("電鍋滷肉", ["五花肉切丁", "放入內鍋，外鍋 2 杯水蒸到跳起"])
    assert eq == ["電鍋"]
    assert analysis.equipment_of("鹹酥雞", ["油溫 170 度下鍋炸至金黃"]) == ["平底鍋／炒鍋"]
    assert analysis.equipment_of("氣炸鹹酥雞", ["放入氣炸鍋 180 度 12 分鐘"]) == ["氣炸鍋"]
    assert "湯鍋" in analysis.equipment_of("燙青菜", ["水滾後汆燙 1 分鐘"])
    assert analysis.equipment_of("涼拌小黃瓜", ["小黃瓜拍碎", "加醬油、醋拌勻"]) == []
    assert analysis.can_make_with(["蒸籠／蒸鍋"], {"電鍋"})          # 電鍋可以代替蒸籠
    assert not analysis.can_make_with(["烤箱"], {"電鍋"})


def test_nlqa_equipment():
    p = nlqa.parse("只有電鍋，想吃飯", lx)
    assert any(c.kind == "equip_only" and c.value == ["電鍋"] for c in p.conds)
    assert not any(c.kind == "method" for c in p.conds)
    p = nlqa.parse("我有氣炸鍋和雞腿", lx)
    assert any(c.kind == "equip" and c.value == "氣炸鍋" for c in p.conds)
    assert not any(c.kind in ("method", "category") for c in p.conds)   # 不是「炸」也不是鍋物
    p = nlqa.parse("沒有烤箱，想做點心", lx)
    assert any(c.kind == "equip_not" and c.value == "烤箱" for c in p.conds)


def test_equipment_check():
    from tsfe.search import Dish
    d = Dish("X", "測試", "飯類", "台灣小吃", "", [], [], set(), equip_sets=[["平底鍋／炒鍋", "湯鍋"], ["電鍋"], ["電鍋"]])
    C = nlqa.Cond
    assert Engine.check(d, C("equip_only", ["電鍋"], True, "")) is True
    assert Engine.check(d, C("equip_only", ["烤箱"], True, "")) is False
    assert Engine.check(d, C("equip", "電鍋", True, "")) is True       # 三份中兩份
    assert Engine.check(d, C("equip", "湯鍋", True, "")) is True       # 三成以上
    assert Engine.check(d, C("equip", "氣炸鍋", True, "")) is False
    assert Engine.check(d, C("equip_not", "電鍋", True, "")) is True   # 有一份不用電鍋
    empty = Dish("Y", "沒有食譜", "飯類", "台灣小吃", "", [], [], set())
    assert Engine.check(empty, C("equip_only", ["電鍋"], True, "")) is None


# ---------------- 飯類熱量：生米和煮熟的白飯分開算 ----------------
def test_cooked_rice_nutrition_key():
    from tsfe.ingredients import nutrition_key
    assert parse_line("白飯 2碗", lx).name == "白米"            # 搜尋、冰箱推薦仍是同一樣食材
    assert nutrition_key("白米", "白飯 2碗") == "白飯"
    assert nutrition_key("白米", "熟白飯-3碗") == "白飯"
    assert nutrition_key("白米", "白米 2杯") == "白米"
    assert nutrition_key("白米", "生白米 1杯") == "白米"
    assert nutrition_key("白米", "蓬萊米粉 100g") == "白米"
    assert parse_line("白米醋 1大匙", lx).name == "醋"


def test_tfda_automap_prefers_raw_rice_and_white_sugar():
    from tsfe.nutri_fetch import PREFER, _best_tfda
    idx = [("A0550601", "白飯", "白米飯、白米"), ("A0500201", "粳米(台稉9號)", "蓬萊米、白米"),
           ("N0100101", "白砂糖", "砂糖"), ("N0300101", "果糖", "")]
    names = ["白米", "米", "白飯", "蓬萊米", "粳米", "白米飯"]
    assert _best_tfda(names, idx)[0] == "A0500201"              # 煮熟的白飯加分，不再搶走生米
    assert _best_tfda(["白飯", "白米飯"], idx)[0] == "A0550601"   # 白飯本身就是熟的
    assert _best_tfda(PREFER["糖"], idx, with_score=True)[0] == "N0100101"


def test_imgeval_ranks_ties():
    """同分取平均名次：整類同分的通道不能全部算成第 1 名。"""
    import numpy as np
    from tsfe.imgeval import ranks
    Z = np.array([[1.0, 1.0, 1.0, 0.0], [0.5, 2.0, 1.0, 0.0]])
    assert ranks(Z, np.array([0, 2])).tolist() == [2.0, 2.0]


def test_discover_remembers_rejected(monkeypatch, tmp_path):
    from datetime import date, timedelta
    from tsfe import discover as d
    monkeypatch.setattr(d, "REJECTED", tmp_path / "discover_rejected.csv")
    monkeypatch.setattr(d, "LOG", tmp_path / "discover_log.csv")
    monkeypatch.setattr(d, "load_existing", lambda: ([], set()))
    monkeypatch.setattr(d, "wiki_candidates", lambda s: {"甲乙糕": "c", "丙丁粿": "c", "戊己餅": "c"})
    status = {"甲乙糕": 404, "丙丁粿": None, "戊己餅": 200}   # 丙丁粿：Cookpad 連不上，不算沒通過

    class F:
        last_status = None
    monkeypatch.setattr(d, "Fetcher", F)

    def links(f, src, q, limit):
        f.last_status = status[q]
        return []
    searched = []
    monkeypatch.setattr(d, "search_links", lambda f, src, q, limit: searched.append(q) or links(f, src, q, limit))
    today = date.today()

    res = d.discover(5)
    assert [r["name"] for r in res["rejected"]] == ["甲乙糕", "戊己餅"]
    assert d.write_rejects(res) == 2
    searched.clear()
    d.discover(5)
    assert searched == ["丙丁粿"]                          # 沒通過的這段期間不再查，往後找
    assert d.recent_rejects(today + timedelta(days=d.RETRY_DAYS)) == set()   # 過了 RETRY_DAYS 會重試


def test_grams_without_name_and_sections():
    from tsfe.ingredients import parse_line, is_section
    p = parse_line("某牌神秘醬 30g", lx)
    assert p.name is None and p.grams == 30
    p = parse_line("沸水1500 mL", lx)
    assert p.grams == 1500 and p.basis == "volume"
    assert parse_line("不知名粉（160g）x2", lx).grams == 160
    assert parse_line("陳皮4克", lx).name == "陳皮"
    assert parse_line("醬油 1 T", lx).unit == "大匙" and parse_line("鹽 1 t", lx).unit == "小匙"
    for s in ["滷汁:", "麵糊材料：", "大腸燙煮：", "器具："]:
        assert is_section(s)
    for s in ["鹽：", "鹽：少許", "醬料：適量", "豬肉 300g"]:
        assert not is_section(s)
