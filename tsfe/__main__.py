"""命令列：

  python -m tsfe run all                    依序執行 12 步
  python -m tsfe run crawl --limit 20       只跑某一步（可加參數）
  python -m tsfe search "30 分鐘內的海鮮料理"
  python -m tsfe fridge "蚵仔、雞蛋、地瓜粉"
  python -m tsfe evaluate                   用 data/eval/queries.csv 比較模型
  python -m tsfe export-web                 匯出網站用的 docs/data/*.json
  python -m tsfe serve                      啟動 Gradio 介面
  python -m tsfe api                        啟動給網站用的 API（FastAPI）
"""
from __future__ import annotations

import argparse
import json
import time

from . import config, db


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tsfe", description="台灣小吃多模態搜尋系統")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("step")
    r.add_argument("--limit", type=int)
    r.add_argument("--only", help="只處理某道料理，例：D112")
    r.add_argument("--refresh", type=int, default=0, help="crawl：另外重新搜尋幾道最久沒更新的料理")
    r.add_argument("--model", default=config.DEFAULT_MODEL, choices=list(config.MODELS))
    s = sub.add_parser("search")
    s.add_argument("text", nargs="?", default="")
    s.add_argument("--image")
    s.add_argument("--model", default=config.DEFAULT_MODEL, choices=list(config.MODELS))
    s.add_argument("-k", type=int, default=8)
    f = sub.add_parser("fridge")
    f.add_argument("text")
    e = sub.add_parser("evaluate")
    e.add_argument("--models", default="jina,clip")
    sub.add_parser("export-web")
    cc = sub.add_parser("clip-compare", help="比較不同大小的 OpenAI CLIP 與 Chinese-CLIP 的照片辨識（結果寫到 data/eval/clip_models.md）")
    cc.add_argument("--models", default="", help="只跑指定的模型代號，以逗號分隔（b32,b16,l14,zh-b16,zh-l14）")
    ie = sub.add_parser("image-eval", help="以圖找圖評估：照片檢索、通道消融、融合方式、混合搜尋 alpha（data/eval/image_retrieval.md）")
    ie.add_argument("--old-ref", help="從這個 git 版本取舊模型的照片向量當對照")
    sub.add_parser("nutrition-download")
    sub.add_parser("nutrition-automap")
    sub.add_parser("report")
    dc = sub.add_parser("discover")
    dc.add_argument("--max", type=int, default=5)
    wi = sub.add_parser("wiki-images")
    wi.add_argument("--limit", type=int)
    wi.add_argument("--redo", action="store_true", help="全部重找")
    sv = sub.add_parser("serve")
    sv.add_argument("--port", type=int, default=7860)
    api = sub.add_parser("api")
    api.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)

    if a.cmd == "run":
        from .pipeline import STEPS
        names = list(STEPS) if a.step == "all" else [a.step]
        with db.session() as con:
            for n in names:
                if n not in STEPS:
                    raise SystemExit(f"沒有這一步：{n}。可用：{', '.join(STEPS)}")
                t = time.time()
                res = STEPS[n](con, limit=a.limit, only=a.only, model=a.model, refresh=a.refresh)
                con.commit()
                print(f"✓ {n} {json.dumps(res, ensure_ascii=False)}（{time.time() - t:.1f}s）")
    elif a.cmd == "search":
        from .search import Engine
        with db.session() as con:
            res = Engine(con, a.model).search(a.text, image=a.image, top_k=a.k)
        print(res.answer)
        for x in res.results:
            print(f"- {x.name}（{x.category}）{x.score:.3f}  " + "；".join(x.why + x.warn))
    elif a.cmd == "fridge":
        from .search import Engine
        with db.session() as con:
            res = Engine(con).fridge(a.text)
        print(json.dumps(res, ensure_ascii=False, indent=1))
    elif a.cmd == "evaluate":
        from .evaluate import run
        run(a.models.split(","))
    elif a.cmd == "export-web":
        from .export_web import export
        print(export())
    elif a.cmd == "clip-compare":
        from .clipcompare import run
        run([m.strip() for m in a.models.split(",") if m.strip()] or None)
    elif a.cmd == "image-eval":
        from .imgeval import run
        run(a.old_ref)
    elif a.cmd == "nutrition-download":
        from .nutri_fetch import download
        print(download())
    elif a.cmd == "nutrition-automap":
        from .nutri_fetch import automap
        print(automap())
    elif a.cmd == "wiki-images":
        from .wiki_images import fetch_all, fetch_extra
        print(fetch_all(a.limit, a.redo))
        if not a.limit:
            print(fetch_extra())   # 照片太少的料理多補幾張
    elif a.cmd == "discover":
        from .discover import discover, write_proposal, write_rejects
        res = discover(a.max)
        print("新增提議：", write_proposal(res))
        print("記下沒通過的候選：", write_rejects(res))
    elif a.cmd == "report":
        from .report import write
        print(write())
    elif a.cmd == "serve":
        from .app import build_ui
        build_ui().launch(server_port=a.port)
    elif a.cmd == "api":
        import uvicorn
        uvicorn.run("tsfe.api:app", port=a.port)


if __name__ == "__main__":
    main()
