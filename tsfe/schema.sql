-- 台灣小吃多模態搜尋系統 資料表
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS dish (
  id TEXT PRIMARY KEY,           -- D001
  name TEXT NOT NULL,
  category TEXT NOT NULL,
  aliases TEXT DEFAULT '',       -- 以「、」分隔
  region TEXT DEFAULT '',
  scope TEXT NOT NULL,           -- 台灣小吃 / 在台常見料理
  seed_ingredients TEXT DEFAULT '',
  difficulty TEXT,               -- 簡單 / 中等 / 費工
  main_method TEXT,
  minutes_median REAL,
  servings_median REAL
);

CREATE TABLE IF NOT EXISTS ingredient (
  name TEXT PRIMARY KEY,         -- 標準名
  parent TEXT,                   -- 上位食材
  grp TEXT,                      -- 大類
  synonyms TEXT DEFAULT '',
  note TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS recipe (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dish_id TEXT NOT NULL REFERENCES dish(id),
  source TEXT NOT NULL,          -- icook / cookpad / ...
  url TEXT UNIQUE NOT NULL,
  title TEXT,
  author TEXT,
  servings REAL,
  minutes REAL,
  minutes_estimated INTEGER DEFAULT 0,
  description TEXT,
  fetched_at TEXT,
  is_representative INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS recipe_ingredient (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  recipe_id INTEGER NOT NULL REFERENCES recipe(id) ON DELETE CASCADE,
  raw TEXT NOT NULL,             -- 原文
  name TEXT,                     -- 對應到的標準食材，對不到為 NULL
  qty REAL,
  unit TEXT,
  grams REAL,                    -- 換算後克數，無法換算為 NULL
  is_optional INTEGER DEFAULT 0,
  basis TEXT                     -- 克數的換算依據：weight / volume / piece / default（估）/ vague（適量的預設值）
);

CREATE TABLE IF NOT EXISTS recipe_step (
  recipe_id INTEGER NOT NULL REFERENCES recipe(id) ON DELETE CASCADE,
  no INTEGER NOT NULL,
  text TEXT NOT NULL,
  heat TEXT,                     -- 大火 / 中火 / 小火
  tool TEXT,                     -- 平底鍋 / 炒鍋 / 電鍋 ...
  minutes REAL,
  actions TEXT,                  -- 步驟的動作（切、爆香、炒…），以「、」分隔
  items TEXT,                    -- 步驟用到的標準食材，以「、」分隔
  PRIMARY KEY (recipe_id, no)
);

-- 食譜用到的廚具（tsfe/analysis.py 的 equipment_of：步驟明講的，加上由做法推出來的）
CREATE TABLE IF NOT EXISTS recipe_equipment (
  recipe_id INTEGER NOT NULL REFERENCES recipe(id) ON DELETE CASCADE,
  equipment TEXT NOT NULL,
  PRIMARY KEY (recipe_id, equipment)
);

CREATE TABLE IF NOT EXISTS recipe_method (
  recipe_id INTEGER NOT NULL REFERENCES recipe(id) ON DELETE CASCADE,
  method TEXT NOT NULL,
  PRIMARY KEY (recipe_id, method)
);

CREATE TABLE IF NOT EXISTS photo (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dish_id TEXT NOT NULL REFERENCES dish(id),
  recipe_id INTEGER REFERENCES recipe(id) ON DELETE SET NULL,
  path TEXT NOT NULL,
  url TEXT,
  width INTEGER,
  height INTEGER,
  keep INTEGER DEFAULT 1         -- filter_images 判定不合格設 0
);

CREATE TABLE IF NOT EXISTS dish_ingredient_stat (
  dish_id TEXT NOT NULL REFERENCES dish(id),
  name TEXT NOT NULL,
  ratio REAL NOT NULL,           -- 出現在多少比例的食譜
  is_core INTEGER NOT NULL,
  PRIMARY KEY (dish_id, name)
);

CREATE TABLE IF NOT EXISTS nutri_tfda (
  code TEXT PRIMARY KEY, name TEXT, kcal REAL, protein REAL, fat REAL, carb REAL,
  fiber REAL, sodium REAL          -- 膳食纖維 g、鈉 mg（每 100 g）
);
CREATE TABLE IF NOT EXISTS nutri_usda (
  fdc_id TEXT PRIMARY KEY, name TEXT, kcal REAL, protein REAL, fat REAL, carb REAL,
  fiber REAL, sodium REAL
);
CREATE TABLE IF NOT EXISTS nutri_map (
  ingredient TEXT PRIMARY KEY, source TEXT NOT NULL, ref TEXT NOT NULL   -- source: tfda / usda
);

CREATE TABLE IF NOT EXISTS recipe_nutrition (
  recipe_id INTEGER PRIMARY KEY REFERENCES recipe(id) ON DELETE CASCADE,
  kcal REAL, protein REAL, fat REAL, carb REAL,   -- 每人份
  coverage REAL,                                  -- 已對應食材佔總重比例
  fiber REAL, sodium REAL                         -- 每人份膳食纖維 g、鈉 mg
);

CREATE TABLE IF NOT EXISTS dish_nutrition (
  dish_id TEXT PRIMARY KEY REFERENCES dish(id),
  kcal REAL, protein REAL, fat REAL, carb REAL,
  confidence TEXT,                -- 可信 / 參考 / 無
  n_recipes INTEGER,
  fiber REAL, sodium REAL
);

CREATE TABLE IF NOT EXISTS dish_tag (
  dish_id TEXT NOT NULL REFERENCES dish(id),
  kind TEXT NOT NULL,             -- texture / flavor / aroma / intensity
  tag TEXT NOT NULL,
  source TEXT DEFAULT 'rule',     -- rule / manual
  PRIMARY KEY (dish_id, kind, tag)
);

CREATE TABLE IF NOT EXISTS tag_synonym (
  word TEXT PRIMARY KEY, kind TEXT NOT NULL, tag TEXT NOT NULL
);
