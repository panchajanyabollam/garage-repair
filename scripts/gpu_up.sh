#!/usr/bin/env bash
# Bring the prototype up on a rented GPU box (RunPod / Vast / Lambda, Ubuntu + CUDA).
# Usage:  PUBLIC_URL=https://<pod-id>-8080.proxy.runpod.net bash scripts/gpu_up.sh
# Same code as the laptop; only PROFILE=gpu changes.
set -euo pipefail
cd "$(dirname "$0")/.."

MODEL="${LLM_MODEL:-Qwen/Qwen3-8B}"
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

# 1. App + voice deps (faster-whisper uses the CUDA libs that ship with the image)
uv venv -q .venv -p 3.12 && . .venv/bin/activate
uv pip install -q -e ".[voice]"

# 2. LLM server: vLLM with tool calling. Qwen3 uses the "hermes" tool parser;
#    for Llama 3.x use --tool-call-parser llama3_json.
#    Memory is capped so Whisper and Kokoro fit on the same card.
if ! curl -s localhost:8000/v1/models >/dev/null; then
  uv venv -q .vllm -p 3.12 && .vllm/bin/python -m ensurepip -q 2>/dev/null || true
  uv pip install -q --python .vllm/bin/python vllm
  nohup .vllm/bin/vllm serve "$MODEL" --port 8000 \
      --enable-auto-tool-choice --tool-call-parser hermes \
      --max-model-len 16384 --gpu-memory-utilization 0.6 > vllm.log 2>&1 &
  echo "waiting for vLLM to load $MODEL (first run downloads weights; see vllm.log)..."
  until curl -s localhost:8000/v1/models >/dev/null; do sleep 5; done
fi

# 3. Quick quality check, then the phone server
PROFILE=gpu LLM_MODEL="$MODEL" receptionist eval || true
PROFILE=gpu LLM_MODEL="$MODEL" receptionist serve --port 8080
