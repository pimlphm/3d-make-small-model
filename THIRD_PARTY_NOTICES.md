# Third party notices

The independently authored project code is MIT licensed.

The reference 9B model is based on Qwen3.5-9B. Its declared chain of derivation includes Jackrong's DeepSeek-V4-Pro-Qwen3.5-9B distillation and xtools-at's Heretic transformation. The i1 Q4_K_M GGUF is published by mradermacher. The source model and quantization repositories declare Apache-2.0. Redistribution must retain applicable source notices. The quantized model is distributed independently from the MIT code.

- https://huggingface.co/Qwen/Qwen3.5-9B
- https://huggingface.co/Jackrong/DeepSeek-V4-Pro-Qwen3.5-9B
- https://huggingface.co/xtools-at/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic
- https://huggingface.co/mradermacher/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-i1-GGUF

REA is MIT licensed and contains third party components described in its own notices. This project calls a separately installed REA CLI.

- https://github.com/morluto/rea/blob/main/LICENSE
- https://github.com/morluto/rea/blob/main/THIRD_PARTY_NOTICES.md

Ollama is MIT licensed and bundles separately licensed runtime components. See its distribution notices.

- https://github.com/ollama/ollama

Gymnasium, NumPy and trimesh are independently installed dependencies. Optional training uses Transformers, TRL, PEFT, Accelerate, datasets, PyTorch and bitsandbytes under their respective licenses.
