"""全域設定：路徑、模型、權重與門檻。

標有「初始值」的數字尚未經評估驗證，請用 `python -m tsfe evaluate` 調整。
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(os.environ.get("TSFE_ROOT", Path(__file__).resolve().parent.parent))
DATA = ROOT / "data"
SEED_DIR = DATA / "seed"
RAW_DIR = DATA / "raw"            # 爬下來的 HTML / JSON 快取
IMG_DIR = DATA / "images"
EMB_DIR = DATA / "embeddings"
NUTRI_DIR = DATA / "nutrition"    # TFDA / USDA 原始檔與對照表
DB_PATH = Path(os.environ.get("TSFE_DB", DATA / "tsfe.sqlite"))

# ---------------- 模型 ----------------
MODELS = {
    "jina": {"name": "jinaai/jina-clip-v2", "translate_query": False},
    "zhclip": {"name": "OFA-Sys/chinese-clip-vit-base-patch16", "translate_query": False},   # 網站用
    "clip": {"name": "openai/clip-vit-base-patch32", "translate_query": True},               # 對照組（2026-12 以前網站用的）
}
DEFAULT_MODEL = "jina"
BROWSER_MODEL = "zhclip"   # 網站在瀏覽器裡用同一組權重的 q8 照片模型（docs/models/，由 tools/export_chinese_clip.py 匯出）算照片向量
BROWSER_MODEL_ID = "chinese-clip-vit-base-patch16"   # docs/models/ 下的資料夾名稱，要和 docs/assets/app.js 的 CLIP_ID 一致

# ---------------- 爬蟲 ----------------
CRAWL_DELAY_SEC = 2.0             # 每個網站兩次請求的最短間隔
CRAWL_MAX_RECIPES_PER_DISH = 6      # 每次搜尋最多取幾份，平均分給啟用的網站
CRAWL_FETCH_FACTOR = 3             # 每次搜尋最多打開「要取份數 × 3」份搜尋結果，找標題對得上料理的
CRAWL_RETRY_EMPTY_DAYS = 7         # 沒有任何相關食譜的料理，隔幾天再重新搜尋一次
CRAWL_KEEP_PER_DISH = 10            # 每道料理最多保留幾份食譜（每日更新時新的優先）
DAILY_REFRESH = 40                  # 每日排程重新搜尋幾道「最久沒更新」的料理（約 12 天輪完一次）
USER_AGENT = "TSFE-course-project/1.0 (+https://github.com/edgar820625/taiwan-street-food)"

# ---------------- 排序權重（初始值）----------------
# score = w_t*s_text + w_i*s_image + w_g*s_ingredient - w_c*penalty
WEIGHTS = {
    "text":   {"text": 0.6, "image": 0.0, "ingredient": 0.4, "penalty": 0.3},
    "image":  {"text": 0.0, "image": 1.0, "ingredient": 0.0, "penalty": 0.0},
    "hybrid": {"text": 0.35, "image": 0.35, "ingredient": 0.3, "penalty": 0.3},
}
TEXT_MIX = (0.5, 0.5)      # s_text = 0.5*文字對食譜文字 + 0.5*文字對照片
TEXT_CLIP_SHARE = 0.7      # 有向量時，s_text = 0.7*CLIP 分數 + 0.3*字詞分數（初始值）
JINA_PHOTOS_PER_DISH = 1   # jina-clip-v2 在 CPU 上很慢，照片每道只編碼 1 張；網站用的 CLIP 全部編碼
IMAGE_MIX = (0.8, 0.2)     # 舊算法（評估報告的對照組）
# 照片 → 料理（tsfe/imgscore.py）：平均照片、最像照片、最像食譜文字、料理名稱文字的權重
IMAGE_W = {"mean": 0.8, "max": 0.2, "recipe": 0.0, "name": 0.0}     # s_image = 0.8*照片對照片 + 0.2*照片對食譜文字
# 外觀相似清單（網站 docs/assets/app.js 的 T.visual 用同樣的值）：外觀分數前 VISUAL_SOFT 名依分數加權（softmax 溫度 VISUAL_TAU），
# 每道候選加上 VISUAL_LAM × 主要食材相近度 + VISUAL_MU × 同分類
VISUAL_SOFT, VISUAL_TAU, VISUAL_LAM, VISUAL_MU = 5, 60, 0.3, 0.08
# 照片分類層（tsfe/photoclf.py）：LDA 線性分類器＋英文外觀描述（data/seed/dish_en.csv）。
# 收縮程度與英文描述權重在匯出網站資料時用交叉驗證從下面的候選裡挑；confident_acc：機率多高才算「有把握」
#（交叉驗證中機率超過門檻的照片，猜對比例至少這麼多）。
PHOTO_CLF = {"folds": 5, "shrink_grid": [0.5, 0.6, 0.7, 0.8], "text_grid": [0.0, 0.05, 0.1, 0.2, 0.3, 0.5, 0.8],
             "confident_acc": 0.8, "prompt": "a photo of {en}.", "prompt_zh": "一張{name}的照片"}
CANDIDATES = 100           # 進入重排序的候選數
INCLUDE_MIN_RATIO = 0.3     # 食材要在至少三成食譜出現（或是主要食材、名稱有）才算「含有」；不到的只在結果太少時補在後面
MINOR_INCLUDE_PENALTY = 0.5
RELAX_BELOW = 3            # 硬條件過濾後少於這個數就放寬
VISUAL_SAME_CATEGORY_CAP = 4
VISUAL_EXCLUDE_MARGIN = 0.03   # 第 1 名比第 2 名高出這麼多才當成「就是這道」、不列進外觀相似（平均照片算法下，留一法猜對 84%）
# 下面兩個和 PHOTO_MISLABEL_GAP 是把 ViT-B/32 的門檻（0.75、0.12、0.08）換算成 Chinese-CLIP 的值，見 data/eval/chinese_clip_web.md
PHOTO_OUTLIER_SIM = 0.77       # 照片和同料理其他照片的相似度低於這個值……
PHOTO_OUTLIER_MARGIN = 0.16    # ……而且比中位數低超過這麼多，就不放上網站（初始值）   # 第 1 名比第 2 名高出這麼多才排除自己
PHOTO_MAIN_TEXT_WEIGHT = 1.0      # 挑主圖：照片和「○○的特寫照片」文字的 CLIP 相似度權重
PHOTO_MAIN_MULTI_PENALTY = 0.15
PHOTO_MAIN_VARIANT_PENALTY = 0.4   # 變化版食譜（多了這道菜本來沒有的主食，如泡麵小籠包）的照片不當主圖   # 挑主圖：食譜標題列了好幾道菜（「滷蛋、鯖魚、時蔬便當」）的扣分
# 照片是不是食物：CLIP 把照片和下面各句比較（softmax，溫度 100），「不是食物」各句的機率加總超過門檻就不放上網站
PHOTO_CONCEPTS = [
    ("a photo of food", True), ("a close-up photo of a dish of food", True), ("a bowl of noodles or soup", True),
    ("a plate of street food", True), ("a drink in a cup", True), ("a dessert or a snack", True), ("raw ingredients for cooking", True),
    ("a photo of a shop sign", False), ("a storefront of a restaurant", False), ("a street scene", False),
    ("a group of people", False), ("a portrait of a person", False), ("a building", False), ("a page of text", False),
    ("a drawing or an illustration", False), ("flowers or plants", False), ("a map", False), ("a logo", False),
]
# 中文版（Chinese-CLIP 用），順序與是不是食物要和上面一致
PHOTO_CONCEPTS_ZH = list(zip([
    "一張食物的照片", "一道菜的特寫照片", "一碗麵或湯", "一盤街頭小吃", "一杯飲料", "一份甜點或點心", "料理用的生鮮食材",
    "一張店家招牌的照片", "餐廳的店面", "街景", "一群人", "一個人的肖像", "一棟建築物", "一頁文字",
    "一張圖畫或插畫", "花或植物", "一張地圖", "一個商標"], [f for _, f in PHOTO_CONCEPTS], strict=True))
NONFOOD_PROB = 0.6
PHOTO_MISLABEL_GAP = 0.07   # 照片和別道料理的平均照片比自己這道像這麼多、標題又提到別道菜，就當成放錯料理（tsfe/export_web.py）
PHOTO_TARGET = 4   # 照片少於這個數量的料理，到維基共享資源／Openverse 補自由授權照片（tsfe/wiki_images.py fetch_extra）

# ---------------- 食材與營養（初始值）----------------
CORE_RATIO = 0.5           # 出現在 ≥50% 食譜的食材視為核心食材
OIL_ABSORPTION = 0.10      # 炸物吸油率
FRY_OIL_MIN_G = 100        # 炸物食譜裡 ≥ 這個克數的油視為炸油：不整鍋計入，改由吸油率估計（tsfe/nutrition.py）
MAX_KCAL_PER_SERVING = 1800   # 作者寫的份數算出每人份超過這個熱量時，份數明顯對不上，改依總重重估
INEDIBLE_FACTOR = 0.10     # 骨頭、整株香草只計 10%
CONF_RELIABLE = 0.8
SERVING_G = 350                   # 食譜沒寫份數時，依可食總重估份數：每人份約 350 克（不含水）
CONF_REFERENCE = 0.6
PANTRY = {"鹽", "糖", "冰糖", "醬油", "米酒", "水", "食用油", "沙拉油", "白胡椒", "黑胡椒", "胡椒鹽", "味精", "醋", "烏醋"}
AROMATICS = {"蒜頭", "薑", "辣椒"}   # 冰箱推薦可選擇視為已有的辛香料

# ---------------- 分類詞彙 ----------------
TEXTURES = ["脆", "酥", "軟", "滑嫩", "Q彈", "黏糯", "綿密", "有嚼勁", "多汁", "濃稠"]
FLAVORS = ["甜", "鹹", "酸", "辣", "苦", "麻", "鮮"]
AROMAS = ["蒜香", "蔥香", "麻油香", "九層塔香", "酒香", "藥膳", "滷香", "沙茶", "咖哩", "炭烤香", "奶香", "茶香", "發酵"]
INTENSITY = ["清淡", "濃郁"]
METHODS = ["炸", "氣炸", "煎", "炒", "蒸", "煮", "燙", "滷", "燉", "烤", "涼拌", "免開火"]
DIFFICULTY = ["簡單", "中等", "費工"]
