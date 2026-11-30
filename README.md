# 3D Make 小模型

本项目将 9B 本地语言模型接入可检查的三维场景工具，提供文本建模、参数编辑、GLB 导出、任务评分和教师示例收集。模型通过 Ollama 返回受 JSON Schema 约束的场景，几何工具验证对象参数后生成网格。

当前版本支持长方体、球体和圆柱体，采用米为单位、Z 轴向上的右手坐标系。场景包含最多 32 个对象，支持位置、尺寸和 RGBA 颜色。本项目适合研究模型工具使用和可验证的构型任务。

## 本地运行

需要 Python 3.11 或以上版本，以及支持 qwen35 的 Ollama。Windows 用户可以把项目克隆到 G 盘，再创建虚拟环境和安装项目。

~~~powershell
git clone https://github.com/pimlphm/3d-make-small-model.git G:\3DMake
cd G:\3DMake
$env:TEMP='G:\3DMake\tmp'
$env:TMP=$env:TEMP
$env:PIP_CACHE_DIR='G:\3DMake\cache\pip'
$env:HF_HOME='G:\3DMake\cache\huggingface'
$env:npm_config_cache='G:\3DMake\cache\npm'
New-Item -ItemType Directory -Path $env:TEMP,$env:PIP_CACHE_DIR,$env:HF_HOME,$env:npm_config_cache -Force
py -3.11 -m venv .venv
.\.venv\Scripts\python -m pip install -e .
~~~

将量化文件放到 model 子目录。model/manifest.json 给出了固定版本、文件名和 SHA-256。将 model/Modelfile 的 FROM 指向下载的文件，然后使用 G 盘专用模型库启动和导入。

~~~powershell
$env:OLLAMA_MODELS='G:\3DMake\models\ollama'
$env:OLLAMA_HOST='127.0.0.1:11435'
$env:HOME='G:\3DMake\runtime\home'
$env:USERPROFILE=$env:HOME
$env:LOCALAPPDATA='G:\3DMake\runtime\home\AppData\Local'
$env:APPDATA='G:\3DMake\runtime\home\AppData\Roaming'
New-Item -ItemType Directory -Path $env:HOME,$env:LOCALAPPDATA,$env:APPDATA -Force
ollama serve
~~~

另开一个终端，指定同一服务地址后运行。

~~~powershell
$env:OLLAMA_HOST='127.0.0.1:11435'
ollama create make3d:9b-q4 -f .\model\Modelfile
.\.venv\Scripts\make3d generate "A blue cylinder on a red square base" --out G:\3DMake\runs\first-scene
~~~

scene.json 保存模型提出的参数，scene.glb 保存实际网格。需要交互编辑时，可启动场景 API。

~~~powershell
.\.venv\Scripts\make3d serve --out G:\3DMake\runs\api --port 8766
~~~

API 支持 GET /api/scene、PUT /api/scene、POST /api/reset、POST /api/objects、PATCH /api/objects/{name}、DELETE /api/objects/{name} 和 POST /api/export。服务仅监听本机。

## REA 环境

本项目实测使用 Node.js 24.22.1 和 REA 6.10.1。

先启动场景 API，再录制包含修改前后状态和响应正文的真实操作。

~~~powershell
.\.venv\Scripts\make3d record --out G:\3DMake\runs\session.har
npx -y rea-agents@6.10.1 environment-build G:\3DMake\runs\session.har G:\3DMake\runs\rea-environment --name make3d-env --json
~~~

REA 根据录制证据构建环境。其标准容器运行方式和依赖见 [REA 环境文档](https://rea.tools/guides/rl-environments/)。

也可以直接启动 REA 原生服务，再让小模型通过 MCP 工具执行建模。以下服务命令保持运行，在另一终端执行 practice。

~~~powershell
npx -y rea-agents@6.10.1 environment-serve G:\3DMake\runs\rea-environment\envs\make3d-env\manifest.json --evidence G:\3DMake\runs\rea-environment\envs\make3d-env\evidence.json --host 127.0.0.1 --port 8767
.\.venv\Scripts\make3d practice "Create one red unit box at the origin" --out G:\3DMake\runs\practice
~~~

practice 先请求模型生成场景和公开建模计划，再调用 REA 工具创建对象，核对状态读回并导出 GLB，结束时重置环境。运行记录保存完整的模型指标和工具调用结果。

## 强化学习和蒸馏

make3d.env.SceneConstructionEnv 实现 Gymnasium 的 reset/step 接口。任务位于 data/tasks.jsonl，动作包括添加、删除、平移、缩放、着色和完成。奖励根据对象类型、位置、尺寸、颜色和任务完成情况计算，错误动作保留此前状态。

可用不同的 Ollama 模型标签或随机种子生成多个版本，记录完整可观察的动作和结果。

~~~powershell
.\.venv\Scripts\make3d collect --tasks data\tasks.jsonl --variants 2 --out G:\3DMake\runs\teacher
~~~

收集记录包含提示词、场景输出、验证分数、教师公开生成的建模计划和实际执行的工具轨迹。SFT 的 -IncludePlan 选项可把建模计划加入训练目标。src/make3d/train.py 提供独立的 SFT 和 GRPO 入口，训练前请阅读 [训练说明](docs/training.md)。真正训练需要兼容的 CUDA PyTorch、可训练的 Hugging Face 检查点和足够显存。当前提供的 GGUF 是上游的量化推理权重，集成环境本身没有更新其权重。

## 模型来源和发布状态

基础模型为 xtools-at/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic，量化来自 mradermacher/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-i1-GGUF。上游声明 Apache-2.0。原始发布者描述其数据蒸馏与 Heretic 处理流程，相关来源列于 [模型清单](model/manifest.json)。

本项目的 3D 功能来自独立编写的场景工具、验证器和训练任务。v0.1.0 发布代码与环境，使用上游量化权重进行实际工具集成。模型生成的几何参数需要经过验证，训练或推理结果以运行记录为准。

项目代码采用 MIT 许可，模型权重和第三方依赖各自遵循原许可。详见 [第三方说明](THIRD_PARTY_NOTICES.md)。
