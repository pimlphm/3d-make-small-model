# Training the 3D scene policy

The training entry point runs supervised fine tuning and group relative policy optimization with Hugging Face TRL. Each run saves a LoRA adapter, tokenizer, normalized source data, metrics and a receipt under the configured project root. Dataset generation and readiness checks report `weights_updated=false`. A completed training run reports `status=trained` after saving the adapter.

The supplied 9B model requires a trainable Transformers checkpoint. Its original source is recorded in `config/training.json`. Supply the matching model repository or a local directory with `config.json` and safetensors weights. The local inference alias and the quantized GGUF file do not contain the training representation used by this entry point.

## Storage and installation

Clone the repository to G, for example `G:/3d-make-small-model`. The PowerShell wrapper uses the repository root by default, or `MAKE3D_HOME` when set. `-ProjectRoot` can name a larger G directory containing the repository and its Python environment. Configuration dataset paths are relative to the repository. Explicit `-Dataset` and output paths are relative to the chosen project root. Inputs, caches and outputs must resolve within that project root. Python, CUDA drivers and the existing system runtime remain prerequisites. The script redirects Hugging Face, datasets, Torch, CUDA compilation, temporary and training output caches to the project root before importing the training libraries.

Install a CUDA-enabled PyTorch build suitable for the NVIDIA driver using the [PyTorch installer](https://pytorch.org/get-started/locally/). Install the remaining packages into the project environment from `requirements-training.txt`. These pins match the documented TRL 1.19.0 interface.

```powershell
$root = 'G:/3d-make-small-model'
$env:PIP_CACHE_DIR = Join-Path $root 'cache/pip'
$env:TEMP = Join-Path $root 'tmp'
$env:TMP = $env:TEMP
& (Join-Path $root '.venv/Scripts/python.exe') -m pip install 'torch==2.14.1+cu130' --index-url https://download.pytorch.org/whl/cu130
& (Join-Path $root '.venv/Scripts/python.exe') -m pip install -r (Join-Path $root 'requirements-training.txt')
& (Join-Path $root 'scripts/train.ps1') -Mode sft -DryRun
```

The original 9B checkpoint has not been trained successfully on an 8 GB GPU in this project. Inference fitting in GPU memory does not establish training capacity. Four-bit base weights, low-rank adapters, batch size one, gradient accumulation and checkpointing reduce memory use. The readiness report checks package presence and CUDA capability. A real model load, backward pass and saved training receipt are required to establish a working hardware configuration. Close GPU-intensive workloads before attempting training. A smaller checkpoint can test the pipeline when explicitly supplied with `-Model`, and its identity is saved in the receipt.

The CUDA command above is the Windows CPython 3.11 build used with the RTX 5060
in this project. The local backend passed an NF4 forward and backward pass and a
small synthetic adapter update on CUDA 13.0.

## Teacher data

Teacher files are UTF-8 JSONL, with one sample per line. Both text prompt and completion pairs and conversational `messages` are accepted. SFT conversation samples must end with the assistant response. GRPO prompt-only conversations must end with the user task. The initial reference dataset is independently authored from the task scenes and carries `source_type=authored_reference`.

```json
{"prompt":"Create one red box at the origin. Return only scene JSON.","completion":"{\"objects\":[{\"name\":\"object_0\",\"type\":\"box\",\"position\":[0,0,0],\"scale\":[1,1,1],\"color\":[1,0,0,1]}]}","reasoning_summary":"Use one box primitive with the requested transform and material.","action_trace":[{"tool":"create_primitive","type":"box"}],"provenance":{"source_type":"authored_reference","license":"MIT"}}
```

The metadata fields `reasoning_summary`, `action_trace` and `provenance` stay in the source data and the run's `prepared-data.jsonl`. The SFT loss is computed on the explicit completion. Add an explanation or demonstrated tool trace to the completion only when that is the output you intend the policy to learn. Imported teacher records should document their source and permitted reuse. Versioned input files and their SHA-256 hashes distinguish datasets across runs.

```json
{"messages":[{"role":"user","content":"Create one red box. Return scene JSON."},{"role":"assistant","content":"{\"objects\":[{\"name\":\"object_0\",\"type\":\"box\",\"position\":[0,0,0],\"scale\":[1,1,1],\"color\":[1,0,0,1]}]}"}],"provenance":{"source_type":"authored_reference","license":"MIT"}}
```

## Supervised learning

The default SFT input is `data/teacher.jsonl` in the repository. Change `-Dataset` to another file beneath the project root. The configuration uses NF4 four-bit base weights on CUDA and LoRA with `target_modules=all-linear`. Text-only Qwen3.5 loading uses the documented `Qwen3_5ForCausalLM` class, including when the source checkpoint contains the multimodal parent configuration.

```powershell
& 'G:/3d-make-small-model/scripts/train.ps1' -Mode sft -DryRun
& 'G:/3d-make-small-model/scripts/train.ps1' -Mode sft -MaxSteps 10
```

SFT can learn a supplied public construction plan alongside its scene. Use the
optional IncludePlan switch with a teacher file containing reasoning_summary.
The field accepts one text step or a list of 1 to 5 nonempty steps, each at most
200 characters. Each completion becomes a JSON object with scene and plan fields,
and the matching output instruction is added to the sample's system message.
The readiness and training receipts record include_plan.

~~~powershell
& 'G:/3d-make-small-model/scripts/train.ps1' -Mode sft -Dataset 'runs/teacher/variants.jsonl' -IncludePlan -DryRun
& 'G:/3d-make-small-model/scripts/train.ps1' -Mode sft -Dataset 'runs/teacher/variants.jsonl' -IncludePlan -MaxSteps 10
~~~

## Reinforcement learning

GRPO reads `data/tasks.jsonl` in the repository, requiring `prompt` and a valid `target_scene` per row. The reward parses each generated completion as scene JSON, validates it with `make3d.scene.validate_scene` and scores it with `make3d.env.score_scene`. The environment measures object identity, primitive type, transforms, material color and extra objects. Invalid scene outputs receive zero reward. Reset and rollout collection can use the same task scenes in the open environment.

The default configuration uses two generations, gradient accumulation two and batch size one. Their effective single-GPU batch size is divisible by the generation count. Generation uses the Transformers backend with `use_vllm=false`, and the configured KL coefficient is zero to avoid loading a separate reference model. The reward provides target feedback only during training. It is not appended to the model's task prompt.

```powershell
& 'G:/3d-make-small-model/scripts/train.ps1' -Mode grpo -DryRun
& 'G:/3d-make-small-model/scripts/train.ps1' -Mode grpo -MaxSteps 10
```

## Saved versions and continuation

Each run gets a timestamped directory under `checkpoints`. The `adapter` subdirectory contains the completed PEFT adapter. A `training-receipt.json` records the input hash, package versions, model source revision, run configuration and outcome. Trainer checkpoint directories include optimizer and scheduler state for continuation. Supply a checkpoint beneath the same project root with `-ResumeFromCheckpoint` to continue. A new run directory receives the subsequent outputs.

The saved adapter uses the Hugging Face PEFT format. To deploy updated weights through Ollama, first merge the adapter into its exact base checkpoint using the supported PEFT workflow, export and quantize the merged model to GGUF, then import that GGUF through an Ollama Modelfile. Keep the base model's required license and source information with each distributed version.

## References

- [TRL SFT 1.19.0](https://huggingface.co/docs/trl/v1.19.0/en/sft_trainer)
- [TRL GRPO 1.19.0](https://huggingface.co/docs/trl/v1.19.0/en/grpo_trainer)
- [Transformers Qwen3.5 text model](https://huggingface.co/docs/transformers/model_doc/qwen3_5)
- [PEFT quantization and QLoRA](https://huggingface.co/docs/peft/main/en/developer_guides/quantization)

## Windows native-library process boundary

Run training through its separate CLI/PowerShell process. This tested Windows
environment can stall in `LoadLibraryExW` when CUDA PyTorch is imported after
OpenCascade in the same interpreter. The local Studio imports CAD only; training
entry points and the optional trainer API check use a separate interpreter.
