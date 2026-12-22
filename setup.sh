#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .bootstrap/bin/uv ]; then
  python3 -m pip install --target .bootstrap uv==0.14.0
fi
if [ ! -x .venv/bin/python ]; then
  .bootstrap/bin/uv venv --python 3.11
fi
.bootstrap/bin/uv pip install -r requirements.txt
mkdir -p .models
cd .models
fetch_model() {
  if ! echo "$2  $1" | shasum -a 256 -c - >/dev/null 2>&1; then
    curl -fsSL --retry 3 -o "$1.partial" "$3/$1"
    echo "$2  $1.partial" | shasum -a 256 -c -
    mv "$1.partial" "$1"
  fi
}
base=https://github.com/dscripka/openWakeWord/releases/download/v0.5.1
fetch_model embedding_model.onnx 70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f "$base"
fetch_model melspectrogram.onnx ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f "$base"
fetch_model hey_jarvis_v0.1.onnx 94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb "$base"
mkdir -p cohere-transcribe-2.0
cd cohere-transcribe-2.0
base=https://huggingface.co/mlx-community/cohere-transcribe-2.0-8bit/resolve/062c60e1cbad7fdb2591235b569fb8ba6b709f8b
fetch_model config.json 9f549dacb6e740d85d5ff8900cd0fc68d8388a8265a18f78f19a1a20018370ed "$base"
fetch_model processor_config.json c6b8badb39b4621af0348edf9c2fca088ff178d8b6e664933c5023ced493b773 "$base"
fetch_model tokenizer.json e1d0e811976d86979b8d4320d26b52c626b45588b1d9bb39846613bdb054fee5 "$base"
fetch_model model.safetensors e9b0b6e871d69f3a79567a335775d1db33cf88c5cfec6f90f2f0f2bdb43f8571 "$base"
cd ../..
if [ ! -d .models/neutts-mini-1 ]; then  # his voice: free, but you accept its terms with a Hugging Face account
  .venv/bin/hf download neuphonic/neutts-mini-1 --revision 0d00c58515ae2063ef41a9781a64005a0bab6ed0 \
    --exclude "japanese/*" --local-dir .models/neutts-mini-1.partial || {
    echo "Accept the terms at https://huggingface.co/neuphonic/neutts-mini-1, run .venv/bin/hf auth login, then ./setup.sh"
    exit 1
  }
  mv .models/neutts-mini-1.partial .models/neutts-mini-1
fi
state=$(.venv/bin/python -c "from jarvis_app.settings import STATE; print(STATE)")
mkdir -p "$state"
swiftc -O macos/audio/main.swift -o "$state/jarvis-audio"  # the microphone and speaker helper
