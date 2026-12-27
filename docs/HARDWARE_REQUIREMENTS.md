# Hardware Requirements & VRAM Optimization Guide

Kimiko runs local models via Ollama alongside PostgreSQL, Redis, Qdrant, FastAPI, and the Next.js dashboard. Use this table to pick sensible settings for your GPU memory budget.

## Recommended Configurations

| Profile | GPU / VRAM | `KIMIKO_VRAM_MODE` | Vision Max Size / JPEG Quality | History Cap | Recommended Models | Expected Context Budget | `KIMIKO_MODEL_IDLE_TIMEOUT` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Low VRAM** | 4 GB GPU | `low` | `800×800` / `70` | 6 messages | `qwen2.5-coder:3b`, `embeddinggemma-2:270m` | `4096` tokens (`KIMIKO_CONTEXT_SAFETY_MARGIN=0.95`) | `300` (5m) |
| **Balanced (Default)** | 6 GB GPU | `medium` | `1024×1024` / `80` | 8 messages | `qwen3.5:4b`, `embeddinggemma-2:270m` | `8192` tokens (`KIMIKO_CONTEXT_SAFETY_MARGIN=0.95`) | `600` (10m) |
| **High VRAM** | 8+ GB GPU | `high` | `1280×1280` / `85` | 8 messages | `qwen3.5:9b`, `qwen3.5:4b`, `embeddinggemma-2:270m` | `8192–16384` tokens | `600` (10m) |
| **Integrated GPU / CPU** | No dedicated VRAM (16+ GB RAM) | `low` | `800×800` / `70` | 6 messages | `qwen2.5-coder:3b` or external API via `/providers` | `4096` tokens | `180` (3m) |

## Token Counting (`tiktoken`)

- Kimiko installs `tiktoken` by default for accurate token budgeting across all VRAM profiles.
- On 4 GB / integrated setups, keep `KIMIKO_CONTEXT_SAFETY_MARGIN=0.95` (default) so `ContextBuilder` automatically drops low-priority conversation history before hitting the context window ceiling.
- Vision and Whisper models unload after `30s` / `KIMIKO_WHISPER_IDLE_TTL_SECONDS` (`300s` default) to preserve VRAM for chat reasoning.

## Related Optimization Guides

- [Project Structure](PROJECT_STRUCTURE.md)
- Configure remote providers (OpenRouter, NVIDIA NIM, Groq, DeepSeek, etc.) at `/providers` if local VRAM is constrained.
