# 網站用的模型

`chinese-clip-vit-base-patch16/`：Chinese-CLIP ViT-B/16 的照片編碼器，8 位元量化的 ONNX，給瀏覽器裡的 transformers.js 用。

- 原始模型：[OFA-Sys/chinese-clip-vit-base-patch16](https://huggingface.co/OFA-Sys/chinese-clip-vit-base-patch16)
  （程式碼 [OFA-Sys/Chinese-CLIP](https://github.com/OFA-Sys/Chinese-CLIP)，MIT 授權；論文 arXiv:2211.01335）
- 修改：只取照片編碼器、轉成 ONNX、量化。由 `.github/workflows/export_chinese_clip.yml` 產生，準確率見 `data/eval/chinese_clip_web.md`。
