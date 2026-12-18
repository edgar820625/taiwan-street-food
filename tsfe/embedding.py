"""CLIP 向量：jina-clip-v2（後端 API，中文直接編碼）、Chinese-CLIP（網站用，中文直接編碼）與 OpenAI CLIP（對照組，查詢先翻成英文）。

輸出到 data/embeddings/<model>/：
- recipe_text.npy  每份食譜一列：「料理名＋標題＋食材＋步驟摘要」的文字向量
- photo.npy        每張保留照片一列
- ids.json         各列對應的 recipe_id / photo_id / dish_id
全部 L2 正規化，所以內積就是 cosine。
"""
from __future__ import annotations

import json
import sqlite3

import numpy as np

from . import config


class Translator:
    """中翻英（Helsinki-NLP/opus-mt-zh-en），直接用 seq2seq 模型，不依賴 transformers 的 pipeline 名稱。"""

    def __init__(self, name: str = "Helsinki-NLP/opus-mt-zh-en"):
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(name)
        self.model = AutoModelForSeq2SeqLM.from_pretrained(name).eval()

    def __call__(self, texts: list[str], batch: int = 16) -> list[str]:
        out = []
        with self.torch.no_grad():
            for i in range(0, len(texts), batch):
                enc = self.tok(texts[i:i + batch], return_tensors="pt", padding=True, truncation=True, max_length=256)
                gen = self.model.generate(**enc, max_new_tokens=160, num_beams=2)
                out += self.tok.batch_decode(gen, skip_special_tokens=True)
        return out


class Encoder:
    def __init__(self, key: str = config.DEFAULT_MODEL, device: str | None = None):
        import torch
        from transformers import AutoModel, AutoProcessor
        self.key = key
        self.cfg = config.MODELS[key]
        self.device = device or ("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
        self.torch = torch
        if key == "jina":
            self.model = AutoModel.from_pretrained(self.cfg["name"], trust_remote_code=True).to(self.device).eval()
        elif key == "zhclip":
            from transformers import ChineseCLIPModel, ChineseCLIPProcessor
            self.model = ChineseCLIPModel.from_pretrained(self.cfg["name"]).to(self.device).eval()
            self.proc = ChineseCLIPProcessor.from_pretrained(self.cfg["name"])
        else:
            from transformers import CLIPModel, CLIPProcessor
            self.model = CLIPModel.from_pretrained(self.cfg["name"]).to(self.device).eval()
            self.proc = CLIPProcessor.from_pretrained(self.cfg["name"])
        self._translator = None

    @staticmethod
    def _l2(x: np.ndarray) -> np.ndarray:
        return x / np.clip(np.linalg.norm(x, axis=1, keepdims=True), 1e-12, None)

    def translate(self, texts: list[str]) -> list[str]:
        """CLIP 對照組：把中文查詢翻成英文（Helsinki-NLP/opus-mt-zh-en）。"""
        if self._translator is None:
            self._translator = Translator()
        return self._translator(texts)

    def text(self, texts: list[str], batch: int = 32, translate: bool = True) -> np.ndarray:
        if self.cfg["translate_query"] and translate:
            texts = self.translate(texts)
        out = []
        with self.torch.no_grad():
            for i in range(0, len(texts), batch):
                chunk = texts[i:i + batch]
                if self.key == "jina":
                    v = self.model.encode_text(chunk)
                else:
                    t = self.proc(text=chunk, return_tensors="pt", padding=True, truncation=True).to(self.device)
                    if self.key == "zhclip":   # transformers 4.x 的 get_text_features 會因為沒有 pooler 而出錯，照 forward() 取 [CLS] 再投影
                        v = self.model.text_projection(self.model.text_model(**t)[0][:, 0, :]).cpu().numpy()
                    else:
                        v = self.model.get_text_features(**t).cpu().numpy()
                out.append(np.asarray(v, dtype=np.float32))
        return self._l2(np.vstack(out)) if out else np.zeros((0, 1), np.float32)

    def image(self, images: list, batch: int = 16) -> np.ndarray:
        from PIL import Image
        imgs = [Image.open(x).convert("RGB") if isinstance(x, (str, bytes)) or hasattr(x, "read") else x for x in images]
        out = []
        with self.torch.no_grad():
            for i in range(0, len(imgs), batch):
                chunk = imgs[i:i + batch]
                if self.key == "jina":
                    v = self.model.encode_image(chunk)
                else:
                    t = self.proc(images=chunk, return_tensors="pt").to(self.device)
                    v = self.model.get_image_features(**t).cpu().numpy()
                out.append(np.asarray(v, dtype=np.float32))
        return self._l2(np.vstack(out))


def recipe_document(con: sqlite3.Connection, recipe_id: int) -> str:
    r = con.execute("SELECT recipe.title, dish.name FROM recipe JOIN dish ON dish.id=dish_id WHERE recipe.id=?", (recipe_id,)).fetchone()
    ings = [x[0] for x in con.execute("SELECT coalesce(name, raw) FROM recipe_ingredient WHERE recipe_id=?", (recipe_id,))]
    steps = [x[0] for x in con.execute("SELECT text FROM recipe_step WHERE recipe_id=? ORDER BY no LIMIT 4", (recipe_id,))]
    return f"{r['name']}。{r['title'] or ''}。食材：{'、'.join(ings)}。做法：{' '.join(steps)}"[:500]


def load_dish_en() -> dict[str, str]:
    """{料理編號: 英文外觀描述}（data/seed/dish_en.csv）。"""
    import csv
    f = config.SEED_DIR / "dish_en.csv"
    if not f.exists():
        return {}
    with open(f, encoding="utf-8") as fh:
        return {r["id"]: r["en"].strip() for r in csv.DictReader(fh) if r.get("en", "").strip()}


def _load_previous(out) -> tuple[dict, dict]:
    """上次算好的向量：{食譜鍵: 向量}、{照片路徑: 向量}。鍵不存在（舊格式）就當作沒有。"""
    try:
        ids = json.loads((out / "ids.json").read_text(encoding="utf-8"))
        t, p = np.load(out / "recipe_text.npy"), np.load(out / "photo.npy")
        return (dict(zip(ids["recipe_key"], t)) if "recipe_key" in ids else {},
                dict(zip(ids["photo_key"], p)) if "photo_key" in ids else {})
    except Exception:
        return {}, {}


def build(con: sqlite3.Connection, key: str = config.DEFAULT_MODEL) -> dict:
    """增量建立：食譜以「網址＋文件內容雜湊」、照片以檔案路徑為鍵，上次算過且沒變的直接沿用，
    只計算新的或內容有變的（data/embeddings 由 workflow 的快取保存）。"""
    import hashlib
    out = config.EMB_DIR / key
    out.mkdir(parents=True, exist_ok=True)
    prev_t, prev_p = _load_previous(out)
    recipes = con.execute("SELECT id, dish_id, url FROM recipe ORDER BY id").fetchall()
    photos = con.execute("SELECT id, dish_id, path FROM photo WHERE keep=1 ORDER BY id").fetchall()
    if key == "jina" and config.JINA_PHOTOS_PER_DISH:
        seen: dict[str, int] = {}
        keep = []
        for x in photos:
            if seen.get(x["dish_id"], 0) < config.JINA_PHOTOS_PER_DISH:
                seen[x["dish_id"]] = seen.get(x["dish_id"], 0) + 1
                keep.append(x)
        photos = keep
    docs = [recipe_document(con, r["id"]) for r in recipes]
    rkeys = [r["url"] + "#" + hashlib.sha1(d.encode()).hexdigest()[:12] for r, d in zip(recipes, docs)]
    pkeys = [x["path"] for x in photos]
    need_t = [i for i, k in enumerate(rkeys) if k not in prev_t]
    need_p = [i for i, k in enumerate(pkeys) if k not in prev_p]
    enc = Encoder(key) if (need_t or need_p) else None
    new_t = enc.text([docs[i] for i in need_t]) if need_t else None
    new_p = enc.image([str(config.ROOT / photos[i]["path"]) for i in need_p]) if need_p else None
    dim = (new_t.shape[1] if new_t is not None else next(iter(prev_t.values())).shape[0] if prev_t else
           new_p.shape[1] if new_p is not None else next(iter(prev_p.values())).shape[0])
    t = np.zeros((len(rkeys), dim), np.float32)
    for i, k in enumerate(rkeys):
        if k in prev_t:
            t[i] = prev_t[k]
    for j, i in enumerate(need_t):
        t[i] = new_t[j]
    p = np.zeros((len(pkeys), dim), np.float32)
    for i, k in enumerate(pkeys):
        if k in prev_p:
            p[i] = prev_p[k]
    for j, i in enumerate(need_p):
        p[i] = new_p[j]
    np.save(out / "recipe_text.npy", t)
    np.save(out / "photo.npy", p)
    # 料理名稱的文字向量（「○○的特寫照片」），挑主圖時用來找「主角就是這道菜」的照片
    dishes = con.execute("SELECT id, name FROM dish ORDER BY id").fetchall()
    name_file, name_vec_file = out / "dish_names.json", out / "dish_name.npy"
    prev_n: dict[str, np.ndarray] = {}
    if name_file.exists() and name_vec_file.exists():
        old_names = json.loads(name_file.read_text(encoding="utf-8"))
        old_vec = np.load(name_vec_file)
        if len(old_names) == len(old_vec) and old_vec.shape[1] == dim:
            prev_n = dict(zip(old_names, old_vec))
    names = [r["name"] for r in dishes]
    need_n = [n for n in dict.fromkeys(names) if n not in prev_n]
    if need_n:
        enc = enc or Encoder(key)
        for n, v in zip(need_n, enc.text([f"{n}的特寫照片" for n in need_n])):
            prev_n[n] = v
    np.save(name_vec_file, np.stack([prev_n[n] for n in names]) if names else np.zeros((0, dim), np.float32))
    # 每道料理的描述：照片分類層的零樣本部分（tsfe/photoclf.py）。Chinese-CLIP 用「一張○○的照片」，
    # 其他模型用英文外觀描述（data/seed/dish_en.csv，不經翻譯）。檔名沿用 dish_en
    en = load_dish_en()
    en_file, en_vec_file = out / "dish_en.json", out / "dish_en.npy"
    if key == "zhclip":
        texts = [config.PHOTO_CLF["prompt_zh"].format(name=r["name"]) for r in dishes]
    else:
        texts = [config.PHOTO_CLF["prompt"].format(en=en[r["id"]]) if r["id"] in en else "" for r in dishes]
    prev_e: dict[str, np.ndarray] = {}
    if en_file.exists() and en_vec_file.exists():
        old_t, old_v = json.loads(en_file.read_text(encoding="utf-8")), np.load(en_vec_file)
        if len(old_t) == len(old_v) and old_v.shape[1] == dim:
            prev_e = {t: v for t, v in zip(old_t, old_v) if t}
    need_e = [t for t in dict.fromkeys(texts) if t and t not in prev_e]
    if need_e:
        enc = enc or Encoder(key)
        for t, v in zip(need_e, enc.text(need_e, translate=False)):
            prev_e[t] = v
    np.save(en_vec_file, np.stack([prev_e[t] if t else np.zeros(dim, np.float32) for t in texts]) if texts else np.zeros((0, dim), np.float32))
    en_file.write_text(json.dumps(texts, ensure_ascii=False), encoding="utf-8")
    # 「是不是食物」的對照文字（Chinese-CLIP 用中文，其他用英文，不經翻譯），匯出網站時用來排除招牌、店面、街景這類照片
    concept_file = out / "concepts.json"
    labels = [c for c, _ in (config.PHOTO_CONCEPTS_ZH if key == "zhclip" else config.PHOTO_CONCEPTS)]
    old = json.loads(concept_file.read_text(encoding="utf-8")) if concept_file.exists() else {}
    if old.get("labels") != labels or not (out / "concepts.npy").exists():
        enc = enc or Encoder(key)
        np.save(out / "concepts.npy", enc.text(labels, translate=False))
        concept_file.write_text(json.dumps({"labels": labels, "food": [f for _, f in config.PHOTO_CONCEPTS]}, ensure_ascii=False), encoding="utf-8")
    name_file.write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
    (out / "ids.json").write_text(json.dumps({
        "recipe_id": [r["id"] for r in recipes], "recipe_dish": [r["dish_id"] for r in recipes], "recipe_key": rkeys,
        "photo_id": [x["id"] for x in photos], "photo_dish": [x["dish_id"] for x in photos], "photo_key": pkeys,
        "dish_id": [r["id"] for r in dishes],
    }, ensure_ascii=False), encoding="utf-8")
    return {"model": key, "recipes": len(rkeys), "photos": len(pkeys), "new_recipes": len(need_t), "new_photos": len(need_p), "dim": int(dim)}
