# 台灣小吃誌：台灣小吃多模態搜尋系統

**Taiwanese Street Food Explorer**：用一句話、食材或一張照片，搜尋 491 道在台灣吃得到的料理，看食譜做法摘要、每人份營養，以及外觀相似的料理。這是課程期末專題。

- 網站（GitHub Pages）：https://edgar820625.github.io/taiwan-street-food/
- 介面有兩種風格，可在頁首切換：**B 食譜雜誌**（預設，米白底、紅色標題）和 **G 夜市霓虹**（深色底、霓虹配色）。

## 目前資料量

以下數字取自 `data/pipeline_report.md`，每次資料管線執行後會更新。

| 項目 | 數量 |
|---|---|
| 料理 | 491 道（台灣小吃 411、在台常見料理 80） |
| 標準食材 | 335 種（含同義詞、上位食材） |
| 有食譜的料理 | 449 道，共 2,222 份食譜（來源：Cookpad） |
| 有照片的料理 | 477 道，網站上共 2,429 張照片（食譜照片、維基共享資源、Openverse） |
| 有營養值的料理 | 387 道（可信 190、參考 197） |
| 食材行對到標準名／換算出克數 | 87%／61% |

## 網站功能

四個頁面：**搜尋**（一句話＋條件＋照片）、**料理頁**（照片、營養、食譜摘要、為什麼推薦、外觀相似）、**冰箱食材**、**外觀相似**（上傳照片）。詳細說明見下方〈系統實作〉第 6 部分。

照片搜尋第一次使用時，會從 cdn.jsdelivr.net 和 huggingface.co 下載約 85 MB 的 CLIP 模型，之後存在瀏覽器快取，再開頁面只會從快取載入（幾秒鐘）；清除瀏覽器資料、使用無痕視窗或換瀏覽器時才需要重新下載。如果網路擋住這兩個網站，頁面會顯示下載失敗的說明。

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

## 系統實作

系統分成兩部分：**離線資料管線**（Python，`tsfe/`，在 GitHub Actions 上每天執行，13 個步驟見 `tsfe/pipeline.py`），以及**線上網站**（純前端，`docs/`）。管線把料理、食譜、照片、營養和向量整理好，匯出成 `docs/data/` 下的 JSON 和二進位向量檔；網站在使用者的瀏覽器裡完成搜尋、比對和顯示。下面依六個部分說明。

### 1. Recipe Dataset Construction（食譜資料集建構）

**料理清單**（`data/seed/dishes.csv`，步驟 `load_seed`）
- 491 道料理，每道有編號、名稱、分類（23 類，如麵食類、粿類、甜品冰品類）、主要食材、別名、地區、範圍（台灣小吃／在台常見料理）。
- 清單會自動擴充：`tsfe/discover.py`（「找新料理」流程）從維基百科的台灣小吃分類找出清單裡還沒有、而且 Cookpad 上有食譜的料理，每次最多提議 5 道，開 PR 讓人審核後才加入。

**食譜爬取**（`tsfe/crawl.py`，步驟 `crawl`）
- 以料理名稱和前兩個別名在 Cookpad 台灣搜尋，打開搜尋結果，讀取頁面內的 schema.org Recipe（JSON-LD）：標題、作者、份數、時間、食材行、步驟、照片網址。
- 只採用標題對得上料理的食譜：標題要含料理名稱或別名（異體字視為相同，如蕃／番、蠣／蜊）；名稱三字以上時，名稱的兩字片段有六成出現在標題也算。名稱後面緊接著內臟、副產品或主食（三杯鴨「舌」、土魠魚羹「麵」）就算另一道菜。搜尋結果前面常混著只沾到一兩個字的食譜，所以最多往後看 3 倍份數。
- 每道料理最多保留 10 份食譜；每天補爬新料理，並重爬 40 道最久沒更新的。沒有任何相關食譜的料理，7 天後或名稱、別名改過後會重新搜尋。
- 遵守 robots.txt、同一網站兩次請求至少間隔 2 秒、快取已抓過的頁面。愛料理的 robots.txt 不允許爬搜尋頁，楊桃美食網的服務條款禁止爬蟲，所以都沒有使用。

**補充照片**（`tsfe/wiki_images.py`，步驟 `wiki_photos_db`）
- 食譜照片不足的料理，依序從維基共享資源（檔名要含料理名稱）、中文維基百科條目主圖（同義導向只接受同一道菜的不同叫法，如波霸奶茶→珍珠奶茶）、Openverse（Creative Commons 圖片，只用在完全沒有照片的料理）找圖，記錄作者、授權與來源頁。
- 店面、招牌、街景、活動照不採用：檔名看得出來的直接排除，人工檢查過的列在 `data/seed/photo_reject.csv`，其餘由第 3 部分的 CLIP 判斷。

### 2. Text and Image Preprocessing（文字與圖片前處理）

**食材行解析**（`tsfe/ingredients.py`、`tsfe/lexicon.py`，步驟 `parse_recipes`、`map_ingredients`、`normalize`）
- 正規化：全形轉半形、去空白、異體字與常見簡體字轉正體（臺→台、葱→蔥、鸡→雞…）。
- 一行拆成多個食材（「蔥、薑、蒜各少許」），略過「醬汁：」這類小標題，辨識「適量」「少許」「可省略」。
- 同義詞表（335 種標準食材，`data/seed/ingredients*.csv`）把各種寫法對到標準名（「蚵仔」→ 牡蠣、「關廟麵」→ 麵條），並記錄上位食材（牡蠣 → 海鮮），讓「含海鮮」能展開成所有海鮮。
- 份量換算成克：依單位表（大匙、小匙、杯、碗、顆、片、斤、兩…，也認得「大🥄」）乘上各食材的單位重量。食譜沒寫份數時，依可食總重估算份數（每人份約 350 克）。目前 87% 的食材行對到標準名、61% 換算出克數。

**步驟分析**（`tsfe/analysis.py`）
- 每一步抽出「動作｜用到的食材」與火候、器具、時間，組成網站上的做法摘要（不轉載步驟全文）。
- 製作方式：取每份食譜裡出現在最多步驟的做法，再取各食譜最常見的為主要做法；熱菜裡的「拌勻」不算涼拌。製作時間：有標示用標示值，沒有就依步驟裡的時間與做法估計。
- 標籤（步驟 `tag_dishes`）：口感（脆、Q彈、綿密…）、風味（甜、鹹、辣…）、香氣、濃淡，用規則從食材、步驟與名稱標註，`data/seed/tags_manual.csv` 的人工標籤優先。名稱開頭的地名（鹽水意麵的「鹽水」）不當成線索；「脆」「酥」只標在主要做法是炸或烤、名稱帶這個字、或屬糕餅類、炸物類的料理。

**圖片前處理**（步驟 `images`、`filter_images`、匯出時）
- 每份食譜下載第一張照片。排除短邊小於 256 px、長寬比超過 2.5 的圖，並用平均雜湊（8×8 aHash）去掉重複照片。
- 同一道料理的照片互相比對（第 3 部分的向量），和其他照片都不像的（混進做法不同的食譜）不放上網站。
- 主圖優先選「主角就是這道菜」的照片：和「○○的特寫照片」文字向量的相似度高者優先，標題列了好幾道菜（便當、整桌菜）的排到後面。

### 3. CLIP-based Multimodal Representation（以 CLIP 建立多模態表示）

**模型**（`tsfe/embedding.py`，步驟 `embedding.build`）
- **CLIP ViT-B/32**（`openai/clip-vit-base-patch32`）：網站在瀏覽器裡用同一組權重（`Xenova/clip-vit-base-patch32`，8 位元量化，約 85 MB），所以網站上傳的照片和管線算好的向量在同一個空間。CLIP 只懂英文，中文文字先用 `Helsinki-NLP/opus-mt-zh-en` 翻譯。
- **jina-clip-v2**（`jinaai/jina-clip-v2`）：多語言模型，中文直接編碼，給後端 API 用，每週日重算；在 CPU 上很慢，所以照片每道只編碼 1 張。

**向量內容**（輸出到 `data/embeddings/<模型>/`，全部 L2 正規化，內積就是 cosine 相似度）
- `recipe_text.npy`：每份食譜一個文字向量，內容是「料理名＋食譜標題＋食材＋步驟摘要」。
- `photo.npy`：每張保留的照片一個圖片向量。
- `dish_name.npy`：每道料理「○○的特寫照片」的文字向量，用來挑主圖。
- `concepts.npy`：「a photo of food」「a photo of a shop sign」「a street scene」等 18 句對照文字的向量。照片和這些句子比較（softmax，溫度 100），「不是食物」各句的機率加總超過 0.6 的維基、Openverse 圖片就不放上網站，清單在 `docs/data/photo_nonfood.json`。
- 增量計算：每份食譜依「網址＋內容雜湊」、每張照片依檔案路徑判斷是否已算過，每天只算新增或變動的部分，一次管線約 10 分鐘。

**匯出給網站**（`tsfe/export_web.py`）：照片向量和食譜文字向量量化成 int8（乘 127 取整數），存成 `photo_vecs.bin`、`recipe_vecs.bin`（約 2,400 張照片 × 512 維，約 1.2 MB），網站載入後直接在記憶體裡比對。

### 4. Multimodal Information Retrieval（多模態資訊檢索）

**查詢理解**（`tsfe/nlqa.py`，網站上是 `docs/assets/app.js` 的 `T.parse`，兩邊規則相同）
- 把一句話拆成條件：料理名稱、含／不含食材（可展開上位食材）、分類、地區（含鄉鎮地名，如鹽水 → 台南）、口感、風味、做法、份數、製作時間、熱量、難易度。
- 每個條件分成**硬條件**（不符合就排除）和**軟條件**（「最好」「偏」這類語氣，不符合只扣分）；處理否定（「不要辣」）。
- 特殊判斷：「想吃甜的、點心、餅乾」又沒提到正餐時偏向甜點與糕餅；已經講了別的分類（「炸物點心」）就保留那個分類。地名是食材名稱一部分時以食材為準（關廟麵是麵條）。

**排序**

```
score = w_t·s_text + w_i·s_image + w_g·s_ingredient − w_c·penalty
```

- 每項分數都先在候選集合內做 min-max 正規化。
- `s_text`：有向量時 = 0.7 × CLIP 分數 + 0.3 × 字詞分數；CLIP 分數 = 0.5 ×（查詢 ↔ 食譜文字）+ 0.5 ×（查詢 ↔ 料理照片）。網站在瀏覽器裡沒有文字模型，只用字詞、食材和條件。
- `s_image` = 0.8 ×（照片 ↔ 照片）+ 0.2 ×（照片 ↔ 食譜文字），每道料理取最相似的那張。
- `s_ingredient`：每個「含某食材」條件各算一次，命中核心食材得 1、非核心得 0.5，再取平均。
- `penalty`：沒滿足的軟條件所佔比例；口感、風味依標籤強弱給分（第 1 個標籤 1 分、第 2 個 0.7、第 3 個 0.5）。同分時，食譜多（較常見）的料理優先。

| 搜尋方式 | w_t | w_i | w_g | w_c |
|---|---|---|---|---|
| 只用文字 | 0.6 | 0 | 0.4 | 0.3 |
| 只用照片 | 0 | 1 | 0 | 0 |
| 文字＋照片 | 0.35 | 0.35 | 0.3 | 0.3 |

**條件放寬**：硬條件過濾後剩不到 3 道時，從最後抽到的硬條件開始放寬，並在畫面上說明放寬了哪些。時間、份數、熱量、難易度沒有資料的料理，先只留確定符合的；不到 3 道才把資料不足的也算進來，並排在後面、標示「資料不足」。

**外觀相似**：照片先算出每道料理的外觀分數，取前 5 名依分數加權（softmax，溫度 60），當成「這張照片大概是什麼」；每道候選再加上 0.3 × 和它們的主要食材相近度（Jaccard，食材先歸到上位食材）＋ 0.08 × 同分類，避免只因顏色、碗盤相近就排進來。第 1 名明顯高於第 2 名（差距 ≥ 0.05）時從清單排除它本身；同一分類最多列 4 道。離線評估（每道台灣小吃取一張照片當查詢）：同分類比例 31.7% → 37.3%，主要食材相近度 0.162 → 0.216，照片相似度幾乎不變（0.846 → 0.833）。

**冰箱推薦**：每道料理的核心食材（清單上的主要食材，去掉常備調料和醬料）全部具備就是「可以直接做」，缺 1～2 樣是「還差一點」；醬料另列「另備醬料」。

**評估**（`tsfe/evaluate.py`，12 題評估集與標準答案在 `data/eval/`）

| 模型 | P@5 | R@10 | MRR |
|---|---|---|---|
| jina-clip-v2 | 0.467 | 0.557 | 0.647 |
| CLIP（ViT-B/32） | 0.367 | 0.503 | 0.561 |

### 5. Nutrition and Calorie Estimation（營養與熱量估算）

**資料來源**（`tsfe/nutri_fetch.py`）
- 以衛福部食藥署（TFDA）食品營養成分資料庫為主，查不到的改用 USDA FoodData Central（Foundation Foods、SR Legacy）。`nutrition-download` 自動下載兩份資料。
- `nutrition-automap` 依名稱自動把標準食材對到 TFDA 整合編號或 USDA fdc_id，結果寫在 `data/nutrition/mapping.csv`；人工修改過的列不會被覆蓋，水固定為 0 kcal。

**計算方式**（`tsfe/nutrition.py`，步驟 `nutrition.compute`）
1. 每份食譜：每樣食材的克數 × 每 100 克的熱量、蛋白質、脂肪、碳水化合物 ÷ 100，加總後除以份數（沒寫份數時依總重估算），得到每人份營養。
2. 每道料理：取各食譜中熱量居中的那份食譜的完整數值。不讓熱量和三大營養素各自取中位數，避免數值彼此對不上。
3. 可信度 = 已對應食材佔總重的比例 × 有份量的食材比例：≥ 0.8 為「可信」，0.6～0.8 為「參考」，更低就不顯示，以免顯示誤差太大的數字。
- 網站同時顯示料理的每人份營養和每份食譜各自的熱量；搜尋時可用「熱量 500 大卡以下」這類條件篩選。目前有營養值的料理 387 道（可信 190、參考 197）。

### 6. Interactive Search Interface（互動式搜尋介面）

網站是 GitHub Pages 上的靜態網頁（`docs/`），所有搜尋都在瀏覽器裡用 JavaScript 完成（`docs/assets/app.js`），不需要伺服器。

- **搜尋頁**（`index.html`）：輸入一句話，系統顯示解析出的條件（可點 × 刪除），並在結果上方附一句回答；可再用範圍、時間、口感、風味、做法、分類按鈕篩選，或附上照片做文字＋照片混合搜尋。搜尋條件記在網址上，可以分享，按「上一頁」回來結果還在。
- **料理頁**（`dish.html`）：主圖與縮圖（點選切換，標示作者與來源）、每人份營養與可信度、各份食譜的食材份量（換算成克）與做法摘要、外觀相似的料理。「為什麼推薦這道」依點進來的地方（搜尋、冰箱、外觀相似、相似料理）說明符合與不符合的條件。
- **冰箱食材**（`fridge.html`）：輸入或點選手邊食材，列出可以直接做和還差一點的料理。
- **外觀相似**（`visual.html`）：上傳照片，用瀏覽器裡的 CLIP 模型算出向量，猜出最可能的料理並列出外觀相似的料理；照片不會上傳到任何伺服器。模型第一次下載後存在瀏覽器快取，之後開頁面會先在背景從快取載入。
- **介面風格**：頁首可切換 B（食譜雜誌）和 G（夜市霓虹）兩種風格。
- **後端 API（選用）**：`python -m tsfe api`（FastAPI）提供同樣的搜尋，可改用 jina-clip-v2；在網站頁首「設定」填入網址即可。另有 `python -m tsfe serve` 的 Gradio 介面。

## 專案結構

```
data/seed/dishes.csv            491 道料理（編號、名稱、分類、主要食材、別名、地區、範圍）
data/seed/ingredients.csv       321 種標準食材（上位食材、大類、同義詞）
data/seed/ingredients_extra.csv 補充食材（水、食用油、蠔油、味醂…）
data/seed/tags_manual.csv       人工確認過的口感／風味標籤
data/seed/discover_log.csv      找新料理提議過的紀錄（避免重複提議）
data/seed/photo_reject.csv      人工確認不是料理本身的圖片（不再採用）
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

## 資料與版權

- **料理清單、食材同義詞表、標籤**：由本專題自行整理。
- **食譜**：爬下來的原始網頁只存在 GitHub Actions 快取，不放進這個 repo。網站只顯示食材清單、自動整理的做法摘要和照片，不轉載步驟全文；每份食譜都標示來源網站、作者、抓取日期與原始連結。
- **圖片**：食譜照片連回原食譜並標示作者；維基共享資源與 Openverse 的圖片標示作者、授權（CC BY、CC BY-SA、CC BY-NC 等）與原始頁面。
- **網站圖示**：食材圖示是自繪的線稿。
- 使用時請遵守各網站的使用條款。

## 授權

程式碼採 MIT 授權。圖片與食譜內容的版權屬原作者，依各自的授權條款使用。
