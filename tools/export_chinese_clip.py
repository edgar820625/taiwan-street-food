"""把 Chinese-CLIP 拆成「照片」與「文字」兩個 ONNX 檔並量化成 q8，給網站的 transformers.js 用。

Xenova/chinese-clip-vit-base-patch16 只有照片＋文字合併的模型（q8 約 191 MB），只做照片辨識也得整包下載。
拆開後上傳照片只要下載照片模型，用中文找照片時才另外下載文字模型。

  python tools/export_chinese_clip.py --out dist/chinese-clip
  python tools/export_chinese_clip.py --out dist/test --random   # 隨機權重，只驗證流程與檔案大小，不需要下載

輸出資料夾照 transformers.js 的檔名排列，可以整個上傳到 Hugging Face：
  config.json、preprocessor_config.json、tokenizer*.json、vocab.txt
  onnx/vision_model_quantized.onnx、onnx/text_model_quantized.onnx
  export_report.json（檔案大小、量化前後向量的 cosine）
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import numpy as np
import torch

MODEL = "OFA-Sys/chinese-clip-vit-base-patch16"
TEXTS = ["一張肉圓的照片", "一張珍珠奶茶的照片", "一張滷肉飯的照片", "一張蚵仔煎的照片"]


class Vision(torch.nn.Module):
    def __init__(self, m):
        super().__init__()
        self.body, self.proj = m.vision_model, m.visual_projection

    def forward(self, pixel_values):
        return self.proj(self.body(pixel_values=pixel_values).pooler_output)


class Text(torch.nn.Module):
    """取 [CLS] 再投影（文字模型沒有 pooler，同 tsfe/clipcompare.py）。"""

    def __init__(self, m):
        super().__init__()
        self.body, self.proj = m.text_model, m.text_projection

    def forward(self, input_ids, attention_mask, token_type_ids):
        h = self.body(input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids)[0]
        return self.proj(h[:, 0, :])


def cosine(a: np.ndarray, b: np.ndarray) -> list[float]:
    n = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    return [round(float(v), 5) for v in (n(a) * n(b)).sum(1)]


def export(module, args: tuple, names: list[str], output: str, axes: dict, dst: Path) -> dict:
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic
    with torch.no_grad():
        ref = module(*args).numpy()
    feed = {n: a.numpy() for n, a in zip(names, args)}
    run = lambda p: ort.InferenceSession(str(p), providers=["CPUExecutionProvider"]).run([output], feed)[0]
    with tempfile.TemporaryDirectory() as td:
        fp32 = Path(td) / "model.onnx"
        torch.onnx.export(module, args, str(fp32), input_names=names, output_names=[output],
                          dynamic_axes={**axes, output: {0: "batch"}}, opset_version=17, dynamo=False)
        # 只量化 MatMul 與 Gather（詞向量）；切圖塊的 Conv 很小，保留 float32
        quantize_dynamic(str(fp32), str(dst), weight_type=QuantType.QUInt8, per_channel=False,
                         op_types_to_quantize=["MatMul", "Gather"], extra_options={"MatMulConstBOnly": True})
        return {"file": dst.name, "MB_fp32": round(fp32.stat().st_size / 1048576, 1), "MB_q8": round(dst.stat().st_size / 1048576, 1),
                "cos_fp32": cosine(ref, run(fp32)), "cos_q8": cosine(ref, run(dst))}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--images", nargs="*", default=[], help="驗證用的真實照片；沒給就用亂數圖")
    ap.add_argument("--random", action="store_true", help="隨機權重（不下載），只驗證流程與大小")
    ap.add_argument("--min-cos", type=float, default=0.95, help="量化後 cosine 低於這個值就失敗（--random 時不檢查）")
    a = ap.parse_args()
    from transformers import ChineseCLIPConfig, ChineseCLIPModel, ChineseCLIPProcessor
    onnx_dir = a.out / "onnx"
    onnx_dir.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(0)
    proc = None
    if a.random:
        cfg = ChineseCLIPConfig(text_config={"vocab_size": 21128}, vision_config={"patch_size": 16}, projection_dim=512)
        cfg._attn_implementation = "eager"
        model = ChineseCLIPModel(cfg).eval()
    else:
        model = ChineseCLIPModel.from_pretrained(a.model, attn_implementation="eager").eval()
        proc = ChineseCLIPProcessor.from_pretrained(a.model)
        proc.save_pretrained(a.out)
    if proc and a.images:
        from PIL import Image
        px = proc(images=[Image.open(p).convert("RGB") for p in a.images], return_tensors="pt")["pixel_values"]
    else:
        px = torch.randn(2, 3, 224, 224)
    if proc:
        t = proc(text=TEXTS, return_tensors="pt", padding=True)
        ids, mask, tt = t["input_ids"], t["attention_mask"], t["token_type_ids"]
    else:
        ids = torch.randint(1, 21128, (2, 12)); mask = torch.ones_like(ids); tt = torch.zeros_like(ids)
    seq = {0: "batch", 1: "sequence"}
    report = {"model": a.model, "random_weights": a.random, "parts": [
        export(Vision(model), (px,), ["pixel_values"], "image_embeds", {"pixel_values": {0: "batch"}},
               onnx_dir / "vision_model_quantized.onnx"),
        export(Text(model), (ids, mask, tt), ["input_ids", "attention_mask", "token_type_ids"], "text_embeds",
               {k: seq for k in ("input_ids", "attention_mask", "token_type_ids")}, onnx_dir / "text_model_quantized.onnx"),
    ]}
    model.config.save_pretrained(a.out)
    (a.out / "export_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    worst = min(min(p["cos_q8"]) for p in report["parts"])
    if not a.random and worst < a.min_cos:
        raise SystemExit(f"量化誤差太大：cosine 最低 {worst} < {a.min_cos}")


if __name__ == "__main__":
    main()
