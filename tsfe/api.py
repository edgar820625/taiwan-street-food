"""給網站（GitHub Pages）呼叫的 API。網站預設在瀏覽器裡用規則式檢索；
在網站右上角「設定」填入這個 API 的網址後，搜尋與外觀相似就會改用 CLIP 模型。

  uvicorn tsfe.api:app --port 8000
"""
from __future__ import annotations

import io

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from PIL import Image

from . import config, db
from .search import Engine

app = FastAPI(title="台灣小吃多模態搜尋 API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
config.IMG_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/data/images", StaticFiles(directory=config.IMG_DIR), name="images")
_engines: dict[str, Engine] = {}


def engine(model: str) -> Engine:
    if model not in _engines:
        con = db.connect()
        db.init(con)
        _engines[model] = Engine(con, model if model in config.MODELS else config.DEFAULT_MODEL)
    return _engines[model]


async def _img(f: UploadFile | None):
    if f is None:
        return None
    return Image.open(io.BytesIO(await f.read())).convert("RGB")


@app.get("/api/health")
def health():
    e = engine(config.DEFAULT_MODEL)
    return {"ok": True, "dishes": len(e.dishes), "vectors": e.vec is not None}


@app.post("/api/search")
async def search(text: str = Form(""), model: str = Form(config.DEFAULT_MODEL), k: int = Form(12), image: UploadFile | None = File(None)):
    return engine(model).search(text, image=await _img(image), top_k=k).to_dict()


@app.post("/api/visual")
async def visual(image: UploadFile = File(...), scope: str = Form("台灣小吃"), model: str = Form(config.DEFAULT_MODEL)):
    return engine(model).visual(await _img(image), scope=scope or None)


@app.get("/api/fridge")
def fridge(have: str, pantry: bool = True, equipment: str = ""):
    """equipment：以「、」分隔的廚具，只留用這些廚具做得出來的料理（例：電鍋、平底鍋／炒鍋）。"""
    eq = [e for e in equipment.split("、") if e] or None
    return engine(config.DEFAULT_MODEL).fridge(have, use_pantry=pantry, equipment=eq)


@app.get("/api/dish/{dish_id}")
def dish(dish_id: str):
    con = db.connect()
    d = con.execute("SELECT * FROM dish WHERE id=?", (dish_id,)).fetchone()
    if not d:
        return {"error": "not found"}
    recipes = []
    for r in con.execute("SELECT * FROM recipe WHERE dish_id=? ORDER BY is_representative DESC, id LIMIT 5", (dish_id,)):
        recipes.append({**dict(r),
                        "ingredients": [dict(x) for x in con.execute("SELECT raw,name,grams FROM recipe_ingredient WHERE recipe_id=?", (r["id"],))],
                        "steps": [dict(x) for x in con.execute("SELECT no,text,heat,tool,minutes FROM recipe_step WHERE recipe_id=? ORDER BY no", (r["id"],))]})
    photos = [x["path"] for x in con.execute("SELECT path FROM photo WHERE dish_id=? AND keep=1 LIMIT 8", (dish_id,))]
    n = con.execute("SELECT * FROM dish_nutrition WHERE dish_id=?", (dish_id,)).fetchone()
    return {"dish": dict(d), "recipes": recipes, "photos": photos, "nutrition": dict(n) if n else None}
