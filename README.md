# 台灣小吃誌：台灣小吃多模態搜尋系統

**Taiwanese Street Food Explorer**：用一句話、食材或一張照片，搜尋 480 道在台灣吃得到的料理。這是課程期末專題。

- 網站（GitHub Pages）：https://edgar820625.github.io/taiwan-street-food/
- 介面採用設計稿的「方案 G」：夜市霓虹配色，搭配雜誌式版面。

## 功能

| 功能 | 網站（不連後端） | 連上後端 API／Gradio |
|---|---|---|
| 自然語言問答：抽出硬條件、軟條件，結果上方附一句回答 | ✓ 規則式 | ✓ 規則式，可再用 LLM 補抽 |
| 文字搜尋（Text → Recipe） | ✓ 字詞＋食材＋條件 | ✓ jina-clip-v2／CLIP 向量 |
| 照片搜尋（Image → Recipe）、混合搜尋 | ✓ 瀏覽器內 CLIP（跑完管線後） | ✓ |
| 外觀相似料理 | ✓ 瀏覽器內 CLIP（跑完管線後） | ✓ CLIP 照片相似度 |
| 冰箱食材推薦：分成「可以直接做」和「還差一點」 | ✓ | ✓ |
| 可解釋檢索：顯示分數組成、食材與條件對照 | ✓ | ✓ |
| 每人份營養（TFDA 為主、USDA 為輔）與可信度 | ✓（跑完管線後） | ✓ |
| 食譜份量、火候與器具，並標示來源 | ✓ 摘要＋原始連結 | ✓ 含步驟全文（僅本機） |

網站是純靜態頁面，所有搜尋都在瀏覽器裡完成，用的是 `docs/data/` 裡的料理清單與同義詞表。

在網站右上角「設定」填入自己啟動的 API 網址後，就會改用 CLIP 模型，也能用照片搜尋、看到爬下來的食譜。

## 專案結構

```
data/seed/dishes.csv        480 道料理（編號、名稱、分類、主要食材、別名、地區、範圍）
data/seed/ingredients.csv   321 種標準食材（上位食材、大類、同義詞）
data/seed/tags_manual.csv   人工確認過的口感／風味標籤（會覆蓋規則標註）
data/nutrition/mapping.csv  食材 ↔ TFDA 整合編碼或 USDA fdc_id 對照表（待填）
data/eval/queries.csv       評估用查詢與標準答案
tsfe/                       Python 套件
  config.py                 路徑、模型、權重與門檻（標「初始值」的都還沒驗證）
  schema.sql, db.py         SQLite 資料表
  lexicon.py                同義詞 → 標準名、上位食材展開（「海鮮」→ 牡蠣、蝦仁…）
  ingredients.py            食材行解析、份量換算成克
  crawl.py                  食譜爬蟲（robots.txt、限速、快取、讀取 schema.org Recipe JSON-LD）
  analysis.py               步驟的火候／器具／時間、12 種製作方式、難易度、口感風味規則
  nutrition.py              TFDA／USDA 載入與每人份營養計算
  nlqa.py                   自然語言 → 條件（硬／軟、否定、份數、時間、熱量…）
  search.py                 排序、條件放寬、說明、冰箱推薦、外觀相似
  embedding.py              jina-clip-v2 與 CLIP 向量
  pipeline.py               離線管線 12 步
  api.py, app.py            FastAPI（給網站）與 Gradio 介面
  evaluate.py               P@5、R@10、MRR 比較
  export_web.py             匯出 docs/data/*.json
docs/                       GitHub Pages 網站（index、dish、fridge、visual）
tests/                      單元測試
```

## 快速開始

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # 只想跑規則式檢索：pip install numpy pytest 就夠

python -m pytest -q                      # 測試
python -m tsfe run load_seed             # 建資料庫、載入料理清單與同義詞
python -m tsfe search "我想找一道適合兩個人吃、含有海鮮，而且製作時間不超過 30 分鐘的台灣料理。"
python -m tsfe fridge "蚵仔、雞蛋、番薯粉、小白菜"
```

## 在 GitHub Actions 上跑完整資料管線（建議）

不用在自己的電腦安裝任何套件：

1. 到 repo 的 **Actions** 分頁，選左側「資料管線」，按 **Run workflow**。
2. 第一次建議「最多處理幾道料理」填 `20` 試跑。確認沒問題後留空，跑全部 480 道。
3. 跑完會自動提交 `docs/data/`（網站資料）、`data/nutrition/mapping.csv`（營養對照表）和 `data/pipeline_report.md`（這次的統計與評估結果）。網站約 1～2 分鐘後更新。

**接續執行**
爬蟲會把已抓過的網頁存在 Actions 快取。一次沒爬完時，再按一次就會從上次停下的地方繼續。

**跑完後網站上會多出的功能**
- 料理頁會有爬到的食譜摘要：份量換算成克數、火候與器具，並附原始連結。
- 每人份營養與可信度。
- 用照片搜尋與外觀相似。網站會在瀏覽器裡下載 CLIP ViT-B/32（約 90 MB）來分析照片，照片不會上傳到任何伺服器。

## 在自己的電腦跑完整資料管線

```bash
python -m tsfe run crawl --limit 20      # 先試 20 道；拿掉 --limit 跑全部（每站 3 秒間隔，約數小時）
python -m tsfe run images
python -m tsfe run parse_recipes
python -m tsfe run normalize             # 會列出最常對不到的食材寫法，可補進同義詞表
python -m tsfe run filter_images
python -m tsfe run load_sources          # 需要先放好營養資料（見下方）
python -m tsfe run nutrition.compute
python -m tsfe run dish_stats
python -m tsfe run tag_dishes
python -m tsfe run embedding.build --model jina
python -m tsfe run embedding.build --model clip
python -m tsfe evaluate                  # 結果寫在 data/eval/report.md
python -m tsfe export-web                # 更新網站資料，再 commit docs/
```

`python -m tsfe run all` 會依序跑完 12 步。每一步都可以單獨重跑，已經抓過的網頁會直接從快取讀取。

### 營養資料

1. **TFDA**：到「食品營養成分資料庫」的政府資料開放平臺頁面下載 CSV（長表格式），存成 `data/nutrition/tfda.csv`。
2. **USDA**：從 FoodData Central 下載 Foundation Foods 和 SR Legacy 的 CSV，把 `food.csv`、`food_nutrient.csv` 放進 `data/nutrition/usda/`。
3. `python -m tsfe nutrition-download` 會自動下載上面兩份資料。
4. `python -m tsfe nutrition-automap` 會自動填 `data/nutrition/mapping.csv` 的空白列，並在 `matched` 欄寫下比對到的樣品名稱，請人工檢查。比對規則是：TFDA 用中文名和同義詞比對，偏好生鮮樣品；比對不到時，把中文名翻成英文去比對 USDA，偏好 raw。人工改過的列不會被覆蓋。

### 啟動介面

```bash
python -m tsfe serve      # Gradio：http://localhost:7860
python -m tsfe api        # API：http://localhost:8000，在網站右上角「設定」填入
```

## 排序方式

```
score = w_t·s_text + w_i·s_image + w_g·s_ingredient − w_c·penalty
```

**各項分數**
- 每項分數都先在候選集合內做 min-max 正規化。
- `s_text` = 0.5 ×（查詢 ↔ 食譜文字）+ 0.5 ×（查詢 ↔ 料理照片）。
- `s_image` = 0.8 ×（照片 ↔ 照片）+ 0.2 ×（照片 ↔ 食譜文字）。
- `s_ingredient`：每個「含某食材」條件各算一次。命中核心食材得 1、非核心得 0.5，再取平均。
- `penalty`：沒滿足的軟條件所佔比例。

**權重**（初始值）

| 搜尋方式 | w_t | w_i | w_g | w_c |
|---|---|---|---|---|
| 只用文字 | 0.6 | 0 | 0.4 | 0.3 |
| 只用照片 | 0 | 1 | 0 | 0 |
| 文字＋照片 | 0.35 | 0.35 | 0.3 | 0.3 |

**條件與放寬**
- 硬條件不符合就排除，軟條件不符合只扣分。
- 硬條件過濾後剩不到 3 道時，會從最後抽到的硬條件開始放寬，並在畫面上告訴使用者放寬了哪些。

**沒有向量時的退路**
沒有建立向量時，`s_text` 改用字元二元組相似度。目前在 12 題評估集上的成績是 P@5 0.40、R@10 0.57、MRR 0.64，可以當作基準線，用來和 CLIP 比較。

## 資料與版權

- **料理清單與食材同義詞表**：由本專題自行整理。
- **爬取的食譜原文**：只存在本機或 Actions 快取（`data/raw/` 已列入 .gitignore），不放進這個 repo。
- **網站上的食譜內容**：只顯示從食譜整理出的數據，包括食材對應、克數、份數、時間、火候與器具、營養估算，並標示來源網站、作者與原始連結；步驟全文不轉載。
- **照片**：照片直接連到原網站的圖片網址，點進去會回到原始食譜。
- **爬取前請注意**：先閱讀各網站的使用條款。爬蟲預設會遵守 robots.txt，並限制請求頻率。
- **網站圖示**：食材圖示是自繪的線稿，沒有使用他人的照片。

## 授權

MIT
