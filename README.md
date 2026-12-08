# 台灣小吃誌：台灣小吃多模態搜尋系統

**Taiwanese Street Food Explorer**：用一句話、食材或一張照片，搜尋 487 道在台灣吃得到的料理，看食譜做法摘要、每人份營養，以及外觀相似的料理。這是課程期末專題。

- 網站（GitHub Pages）：https://edgar820625.github.io/taiwan-street-food/
- 介面有兩種風格，可在頁首切換：**B 食譜雜誌**（預設，米白底、紅色標題）和 **G 夜市霓虹**（深色底、霓虹配色）。

## 目前資料量

以下數字取自 `data/pipeline_report.md`，每次資料管線執行後會更新。

| 項目 | 數量 |
|---|---|
| 料理 | 487 道（台灣小吃 407、在台常見料理 80） |
| 標準食材 | 335 種（含同義詞、上位食材） |
| 有食譜的料理 | 444 道，共 2,126 份食譜（來源：Cookpad） |
| 有照片的料理 | 478 道，共 2,335 張照片（食譜照片、維基共享資源、Openverse） |
| 有營養值的料理 | 377 道（可信 185、參考 192） |
| 食材行對到標準名／換算出克數 | 87%／61% |

## 網站功能

網站是純靜態頁面，搜尋、冰箱推薦、照片比對都在瀏覽器裡完成，不需要後端。

| 頁面 | 功能 |
|---|---|
| **搜尋**（index.html） | 輸入一句話（例：「不要辣的豬肉料理，最好是Q彈的」），系統抽出硬條件、軟條件，並在結果上方附一句回答；可再用範圍、時間、口感、風味、做法、分類按鈕篩選，也能點 × 刪掉解析出的條件；也可附上照片做文字＋照片混合搜尋。搜尋條件記在網址上，可以分享，從料理頁按「上一頁」回來結果還在。 |
| **料理頁**（dish.html） | 主圖與縮圖（標示作者與來源）；每人份營養與可信度；最多 10 份食譜的食材份量（換算成克）與自動整理的做法摘要（動作、食材、火候、器具、時間）；「為什麼推薦這道」依點進來的頁面說明理由；外觀相似的料理。 |
| **冰箱食材**（fridge.html） | 輸入或點選手邊食材，分成「可以直接做」和「還差一點」（缺 1～2 樣）；醬料另列為「另備醬料」。可用頓號、逗號或空白分隔，簡體字會自動轉成正體。 |
| **外觀相似**（visual.html） | 上傳一張料理照片，在瀏覽器裡用 CLIP 模型和 2,300 多張食譜照片比對，猜出最可能的料理並列出外觀相似的料理；照片不會上傳到任何伺服器。 |

照片搜尋第一次使用時，會從 cdn.jsdelivr.net 和 huggingface.co 下載約 90 MB 的 CLIP 模型（Xenova/clip-vit-base-patch32，8 位元量化版）。模型下載一次後會存在瀏覽器快取裡，之後再開頁面只會從快取載入（幾秒鐘），不會重新下載；下載過的瀏覽器在打開搜尋頁或外觀相似頁時，就會先在背景載入模型。清除瀏覽器資料、使用無痕視窗或換瀏覽器時，才需要重新下載。如果網路擋住這兩個網站，頁面會顯示下載失敗的說明。

頁首「設定」只給開發者使用：在自己的電腦執行 `python -m tsfe api` 後填入網址，搜尋就改由後端處理，可以用較大的 jina-clip-v2 模型。

## 自動更新

資料由 GitHub Actions 在雲端更新，不需要開著自己的電腦。

| 流程 | 檔案 | 做什麼 |
|---|---|---|
| 資料管線 | `.github/workflows/pipeline.yml` | 爬新料理的食譜，並重爬 40 道最久沒更新的；解析、營養、標籤、向量、評估，最後更新 `docs/data/` 和報告。週日另外建 jina-clip-v2 向量。 |
| 找新料理 | `.github/workflows/discover.yml` | 從維基百科的台灣小吃分類找清單裡還沒有、而且 Cookpad 上有食譜的料理，每次最多提議 5 道，開 PR（分支 `discover/new-dishes`）讓人審核，合併後才會加入。 |
| 料理圖片 | `.github/workflows/photos.yml` | 替照片不足的料理找自由授權圖片（見下方「圖片來源」）。 |
| 營養診斷 | `.github/workflows/diag.yml` | 列出營養計算的覆蓋情況，用來除錯。 |

**排程**：每天台灣時間 13:43，由 Claude 雲端排程依序啟動「找新料理」和「資料管線」（等同在 Actions 分頁按 Run workflow）。workflow 檔案裡也設了 GitHub cron（13:40、14:00），但 GitHub 排程在這個 repo 一直沒有穩定觸發，所以改用外部排程啟動；兩者同時觸發也不會重複執行，因為資料管線同一時間只會跑一份。

爬下來的網頁、圖片和營養資料放在 Actions 快取裡，每次只處理新增或變動的部分，一次約 10 分鐘。

## 資料怎麼來

**食譜**
- 來源只有 Cookpad 台灣，讀取頁面裡的 schema.org Recipe（JSON-LD）。愛料理的 robots.txt 不允許爬搜尋頁，楊桃美食網的服務條款禁止爬蟲，所以都沒有使用。
- 爬蟲遵守 robots.txt，同一網站兩次請求至少間隔 2 秒，並快取已抓過的頁面。
- 只採用標題對得上料理名稱或別名的食譜（例：搜「豬油拌飯」時不收「麻油豬湯飯」）。找不到相關食譜的料理，7 天後或名稱、別名修改後會再搜尋一次。

**食材與份量**
- 同義詞表把各種寫法對到標準名（「蚵仔」→ 牡蠣、「葱」→ 蔥、常見簡體字 → 正體），並能展開上位食材（「海鮮」→ 牡蠣、蝦仁…）。
- 份量依單位換算成克（大匙、杯、顆、片…，也認得「大🥄」這類寫法）。食譜沒寫份數時，依可食總重估算（每人份約 350 克）。

**營養**
- 以衛福部食藥署（TFDA）食品營養成分資料庫為主，查不到的改用 USDA FoodData Central（Foundation Foods、SR Legacy）；`nutrition-download` 會自動下載，`nutrition-automap` 會自動建立食材對照，結果寫在 `data/nutrition/mapping.csv`，人工修改過的列不會被覆蓋。
- 每份食譜算出每人份營養，料理取熱量居中的那份食譜的完整數值，避免熱量和三大營養素各自取中位數而對不上。
- 可信度 = 已對應食材佔總重的比例 × 有份量的食材比例：≥ 0.8 為「可信」，0.6～0.8 為「參考」，更低就不顯示。

**標籤與製作方式**
- 口感、風味、香氣、濃淡用規則從食材和步驟標註，`data/seed/tags_manual.csv` 的人工標籤優先。
- 「脆」「酥」只標在主要做法是炸或烤、名稱帶這個字、或屬於糕餅類、炸物類的料理，湯品不標。
- 主要做法取每份食譜裡出現在最多步驟的做法，再取各食譜最常見的；熱菜裡的「拌勻」不算涼拌。

**圖片來源**（依序）
1. Cookpad 食譜照片：連回原食譜並標示作者。同一道料理裡和其他照片差太多的會被排除；主圖優先選「主角就是這道菜」的照片，標題列了好幾道菜（便當、整桌菜）的排到後面。
2. 維基共享資源：檔名要包含料理名稱，或取中文維基百科條目的主圖。維基把料理名導向別的條目時，只有兩者是同一道菜的不同叫法才採用（「波霸奶茶」→「珍珠奶茶」可以，「大腸麵線」→「蚵仔麵線」不行），並註明取自哪個條目。
3. Openverse（彙整 Flickr 等 Creative Commons 圖片）：只用在完全沒有照片的料理，標題要包含料理名稱，排除畫作和整桌菜的照片，並標示作者、授權與原始頁面。

## 專案結構

```
data/seed/dishes.csv            487 道料理（編號、名稱、分類、主要食材、別名、地區、範圍）
data/seed/ingredients.csv       321 種標準食材（上位食材、大類、同義詞）
data/seed/ingredients_extra.csv 補充食材（水、食用油、蠔油、味醂…）
data/seed/tags_manual.csv       人工確認過的口感／風味標籤
data/seed/discover_log.csv      找新料理提議過的紀錄（避免重複提議）
data/nutrition/mapping.csv      食材 ↔ TFDA 整合編號或 USDA fdc_id 對照表
data/eval/                      評估查詢與結果報告
data/pipeline_report.md         每次管線執行的統計報告
tsfe/                           Python 套件
  config.py                     路徑、模型、權重與門檻
  schema.sql, db.py             SQLite 資料表
  lexicon.py                    同義詞 → 標準名、上位食材展開、異體字與簡體字
  ingredients.py                食材行解析、份量換算成克
  crawl.py                      食譜爬蟲（robots.txt、限速、快取、JSON-LD、標題相關性）
  analysis.py                   步驟摘要、火候／器具／時間、製作方式、難易度、口感風味規則
  nutrition.py, nutri_fetch.py  TFDA／USDA 下載、自動對照、每人份營養
  nlqa.py                       自然語言 → 條件（硬／軟、否定、份數、時間、熱量…）
  search.py                     排序、條件放寬、說明、冰箱推薦、外觀相似
  embedding.py                  jina-clip-v2 與 CLIP 向量（中文先翻成英文給 CLIP）
  wiki_images.py                維基共享資源、維基百科、Openverse 圖片
  discover.py                   找新料理並開 PR
  pipeline.py                   離線管線 13 步
  export_web.py, report.py      匯出網站資料、產生管線報告
  api.py, app.py                FastAPI（給網站「設定」用）與 Gradio 介面
  evaluate.py                   P@5、R@10、MRR 比較
docs/                           GitHub Pages 網站（index、dish、fridge、visual 與 assets、data）
tools/diag_nutrition.py         營養診斷
tests/                          單元測試
```

## 在自己的電腦執行

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # 只想跑規則式檢索：pip install numpy requests pytest 就夠

python -m pytest -q                      # 測試
python -m tsfe run load_seed             # 建資料庫、載入料理清單與同義詞
python -m tsfe search "我想找一道適合兩個人吃、含有海鮮，而且製作時間不超過 30 分鐘的台灣料理。"
python -m tsfe fridge "蚵仔、雞蛋、番薯粉、小白菜"
```

### 完整資料管線

```bash
python -m tsfe run load_seed
python -m tsfe nutrition-download        # 下載 TFDA、USDA 營養資料
python -m tsfe nutrition-automap         # 自動建立食材對照
python -m tsfe run load_sources
python -m tsfe run map_ingredients
python -m tsfe run crawl --limit 20      # 先試 20 道；--refresh 40 另外重爬 40 道最久沒更新的
python -m tsfe run parse_recipes
python -m tsfe run images
python -m tsfe wiki-images               # 維基／Openverse 圖片（--redo 全部重找）
python -m tsfe run wiki_photos_db
python -m tsfe run normalize             # 會列出最常對不到的食材寫法，可補進同義詞表
python -m tsfe run filter_images
python -m tsfe run nutrition.compute
python -m tsfe run dish_stats
python -m tsfe run tag_dishes
python -m tsfe run embedding.build --model clip
python -m tsfe run embedding.build --model jina
python -m tsfe evaluate                  # 結果寫在 data/eval/
python -m tsfe report                    # data/pipeline_report.md
python -m tsfe export-web                # 更新 docs/data/
```

`python -m tsfe run all` 會依序跑完 13 步，每一步都可以單獨重跑；`--only D112` 只處理一道料理。其他指令：`discover --max 5`（找新料理）。

### 啟動介面

```bash
python -m tsfe serve      # Gradio：http://localhost:7860
python -m tsfe api        # API：http://localhost:8000，在網站頁首「設定」填入
```

## 排序方式

```
score = w_t·s_text + w_i·s_image + w_g·s_ingredient − w_c·penalty
```

**各項分數**
- 每項分數都先在候選集合內做 min-max 正規化。
- `s_text`：有向量時 = 0.7 × CLIP 分數 + 0.3 × 字詞分數；CLIP 分數 = 0.5 ×（查詢 ↔ 食譜文字）+ 0.5 ×（查詢 ↔ 料理照片）。網站在瀏覽器裡只用字詞、食材和條件。
- `s_image` = 0.8 ×（照片 ↔ 照片）+ 0.2 ×（照片 ↔ 食譜文字）。
- `s_ingredient`：每個「含某食材」條件各算一次，命中核心食材得 1、非核心得 0.5，再取平均。
- `penalty`：沒滿足的軟條件所佔比例。口感、風味依標籤強弱給分（第 1 個標籤 1 分、第 2 個 0.7、第 3 個 0.5）。
- 同分時，食譜多（較常見）的料理優先。

**權重**（初始值）

| 搜尋方式 | w_t | w_i | w_g | w_c |
|---|---|---|---|---|
| 只用文字 | 0.6 | 0 | 0.4 | 0.3 |
| 只用照片 | 0 | 1 | 0 | 0 |
| 文字＋照片 | 0.35 | 0.35 | 0.3 | 0.3 |

**條件與放寬**
- 硬條件不符合就排除，軟條件不符合只扣分。
- 時間、份數、熱量、難易度沒有資料的料理，先只留確定符合的；確定符合的不到 3 道，才把資料不足的也算進來，並排在後面、標示「資料不足」。
- 硬條件過濾後仍剩不到 3 道時，從最後抽到的硬條件開始放寬，並在畫面上說明放寬了哪些。
- 「想吃甜的、點心、餅乾」又沒提到正餐時偏向甜點與糕餅；但已經講了別的分類（例：「炸物點心」）就保留那個分類。

**外觀相似**：先用照片算出每道料理的外觀分數，取前 5 名依分數加權，當成「這張照片大概是什麼」；每道候選再加上 0.3 × 和它們的主要食材相近度（Jaccard，食材先歸到上位食材）＋ 0.08 × 同分類，避免只因顏色、碗盤相近就排進來（例：牛汶水不再列出珍珠奶茶、四神湯）。離線評估（每道台灣小吃取一張照片當查詢）：同分類比例 31.7% → 37.3%，主要食材相近度 0.162 → 0.216，照片相似度幾乎不變（0.846 → 0.833）。第 1 名明顯高於第 2 名時（差距 ≥ 0.05），從清單排除它本身；同一分類最多列 4 道。料理頁的「外觀相似的料理」用同一套方法。

**評估**（12 題評估集，`data/eval/`）

| 模型 | P@5 | R@10 | MRR |
|---|---|---|---|
| jina-clip-v2 | 0.467 | 0.557 | 0.647 |
| CLIP（ViT-B/32） | 0.367 | 0.503 | 0.561 |

## 資料與版權

- **料理清單、食材同義詞表、標籤**：由本專題自行整理。
- **食譜**：爬下來的原始網頁只存在 GitHub Actions 快取，不放進這個 repo。網站只顯示食材清單、自動整理的做法摘要和照片，不轉載步驟全文；每份食譜都標示來源網站、作者、抓取日期與原始連結。
- **圖片**：食譜照片連回原食譜並標示作者；維基共享資源與 Openverse 的圖片標示作者、授權（CC BY、CC BY-SA、CC BY-NC 等）與原始頁面。
- **網站圖示**：食材圖示是自繪的線稿。
- 使用時請遵守各網站的使用條款。

## 授權

程式碼採 MIT 授權。圖片與食譜內容的版權屬原作者，依各自的授權條款使用。
