"""CLIP 向量：jina-clip-v2（主模型，中文直接編碼）與 OpenAI CLIP（對照組，查詢先翻成英文）。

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

    def text(self, texts: list[str], batch: int = 32) -> np.ndarray:
        if self.cfg["translate_query"]:
            texts = self.translate(texts)
        out = []
        with self.torch.no_grad():
            for i in range(0, len(texts), batch):
                chunk = texts[i:i + batch]
                if self.key == "jina":
                    v = self.model.encode_text(chunk)
                else:
                    t = self.proc(text=chunk, return_tensors="pt", padding=True, truncation=True).to(self.device)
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


def build(con: sqlite3.Connection, key: str = config.DEFAULT_MODEL) -> dict:
    enc = Encoder(key)
    recipes = con.execute("SELECT id, dish_id FROM recipe ORDER BY id").fetchall()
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
    t = enc.text(docs)
    p = enc.image([str(config.ROOT / x["path"]) for x in photos]) if photos else np.zeros((0, t.shape[1]), np.float32)
    out = config.EMB_DIR / key
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "recipe_text.npy", t)
    np.save(out / "photo.npy", p)
    (out / "ids.json").write_text(json.dumps({
        "recipe_id": [r["id"] for r in recipes], "recipe_dish": [r["dish_id"] for r in recipes],
        "photo_id": [x["id"] for x in photos], "photo_dish": [x["dish_id"] for x in photos],
    }, ensure_ascii=False), encoding="utf-8")
    return {"model": key, "recipes": len(recipes), "photos": len(photos), "dim": int(t.shape[1])}
