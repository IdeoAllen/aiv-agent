#!/usr/bin/env bash
# 下载本地唇形（MuseTalk v1.5）推理所需权重到 models-local/。
# 仅开发机/构建机使用，不随产品分发；失败可重复执行（curl -C - 断点续传）。
set -u
BASE="https://hf-mirror.com"
DEST="${1:-$(cd "$(dirname "$0")/.." && pwd)/models-local}"

get() {  # get <repo> <remote_path> <local_path>
  local url="$BASE/$1/resolve/main/$2" out="$DEST/$3"
  mkdir -p "$(dirname "$out")"
  if [ -s "$out" ] && [ "$(stat -c%s "$out")" -gt 1024 ]; then
    echo "[skip] $3 ($(stat -c%s "$out") bytes)"
    return 0
  fi
  echo "[get ] $3"
  curl -sL --retry 20 --retry-delay 3 --retry-all-errors -C - -o "$out" "$url"
  echo "       -> $(stat -c%s "$out" 2>/dev/null || echo 0) bytes"
}

get TMElyralab/MuseTalk musetalkV15/musetalk.json musetalkV15/musetalk.json
get TMElyralab/MuseTalk musetalkV15/unet.pth     musetalkV15/unet.pth
get stabilityai/sd-vae-ft-mse config.json        sd-vae/config.json
get stabilityai/sd-vae-ft-mse diffusion_pytorch_model.safetensors sd-vae/diffusion_pytorch_model.safetensors
get ManyOtherFunctions/face-parse-bisent 79999_iter.pth          face-parse-bisent/79999_iter.pth
get ManyOtherFunctions/face-parse-bisent resnet18-5c106cde.pth   face-parse-bisent/resnet18-5c106cde.pth
for f in config.json preprocessor_config.json model.safetensors tokenizer.json tokenizer_config.json \
         vocab.json merges.txt normalizer.json special_tokens_map.json generation_config.json added_tokens.json; do
  get openai/whisper-tiny "$f" "whisper/$f"
done
echo "DONE $DEST"
du -sh "$DEST"
