# 3D Maker

从草图、轴系 DXF 或机型库生成三维装配和可编辑二维工程图。工作台自动建立轴系有限元模型，提供临界转速、非平衡响应和升降速回放。结果用于概念设计与方案核对，不能直接用于投产或确定安全转速。

**[下载 v0.9.0 与承力路径示例](https://github.com/pimlphm/3d-make-small-model/releases/tag/v0.9.0)** · [静子、机匣和支承的使用说明](docs/load-paths.md)

轴盘正视图和轴系 DXF 默认补入轴承、支板、机匣和鞍座。整机可以分开看转子、静子与机匣，按支点查看自重反力和接触证据，单件图按需生成。民用双转子涡扇样机有四条从轴颈到机匣法兰的路径。

![低压前支承的纵剖、接口标注和反力](docs/ct-support.png)

**[v0.8.0 故障与草图示例](https://github.com/pimlphm/3d-make-small-model/releases/tag/v0.8.0)** · [v0.7.1 剖视样图](https://github.com/pimlphm/3d-make-small-model/releases/tag/v0.7.1) · [v0.7.0 单件图册](https://github.com/pimlphm/3d-make-small-model/releases/tag/v0.7.0) · [机型、工程图与计算说明](docs/rotating-machinery.md) · [导入示例](examples/rotors)

**[草图补形、选择出图与故障模拟](docs/interactive.md)**　导入草图先看三维。按图号、名称或总成查找零件，勾选后按需下载 DXF 与 SVG。具备轴系梁模型的装配可以进行转子不平衡、联轴器不对中、支承退化和局部碰摩的健康对照与慢放。

![双转子涡扇的稳速故障模拟](docs/ct10-faults.png)

**[沿轴线剖视与局部放大](docs/drafting.md#沿轴线剖视与局部放大)**　选“全剖”或“半剖”，用滚轮、双击或框选放大。可直接定位样机的前轴承、机匣螺栓、级间封严和燃油喷嘴。在二维总装图中选择“按三维剖切重绘”，即可生成同一根轴、同一角度的可编辑 DXF。

![双转子涡扇纵向半剖，上方保留外形，下方显示内部](docs/ct10-half.png)

**[民用双转子涡扇整机](docs/civil-turbofan.md)**　以一台样机演示 10 个总成、314 个零件组、4,541 个装配实例。目录可单列 2,191 个非叶片件。全套含整机、总成与逐件图纸，提供可编辑 DXF、STEP 和气泡检验表。附件内部等细节仍有简化。

**[A3 工程图与出图审查](docs/drafting.md)**　可编辑 DXF、第一角法、断面标记、独立尺寸偏差和锁定的打印比例。打开“出图审查”查看自动检查和待核事项。[早期 12 台样机图册](https://github.com/pimlphm/3d-make-small-model/releases/tag/v0.6.0)含 1,301 张单件图。

**单件图与质检**　选择具体叶片、滚子或螺栓，点“单件图”再点“气泡质检”。图纸、检验记录和报表按装配中的单个实体分开。点击“全机图册”下载整机的三视图与检验表。[操作方法与限制](docs/inspection.md)

![四级蒸汽轮机剖视图](docs/machines/steam_turbine.png)

**连接检查**　选中零件，展开“查看连接”，点击相邻件即可单独查看这两个实体。点“适应”看全貌，点“返回总装”恢复。工作台在导出机型库装配前检查共享面和实体穿插，并单列滚道接触。[连接验证方法和范围](docs/rotating-machinery.md#连接复核)

机型库共 13 种，包括蒸汽轮机、涡轮增压器、离心鼓风机、贯流风机、辐条飞轮、V 带轮和弹性柱销联轴器等。每种装配都有独立的零件和构型参数。工程图含总图、零件图、断面、可编辑尺寸和加工要求。

## 快速开始

Windows 上安装含 py 启动器的 64 位 Python 3.11，解压项目后双击 `Start.cmd`。首次运行联网安装依赖。打开 <http://127.0.0.1:8768/>，选择机型并点击“生成示例”。无需下载模型即可生成样机和图纸。

也可以在项目根目录用独立的 Python 环境启动。

```shell
python -m pip install ".[cad]"
make3d studio --out runs/studio --port 8768
```

公开源码不含模型权重。整机照片自动分类和复杂草图理解需要另行配置下文的本地视觉服务。单张图片无法确定遮挡结构或绝对尺寸，生成后请核对机型、几何和参数来源。公开版的矩阵响应使用独立的 NumPy 和 SciPy 实现。

## 本地模型与工具

本项目将 9B 本地模型接入可检查的三维工具，提供草图建模、参数化 CAD 装配、文本场景、任务评分和教师示例收集。模型通过 Ollama 返回受 JSON Schema 约束的建模参数，本地几何工具验证并生成实体和网格。

草图工作室使用同一份 9B 语言 GGUF 加同源视觉投影器，通过真实图片输入生成概念 CAD 装配，支持旋转剖面、拉伸、管壳、锥体、叶片阵列、孔与切槽。结果包括 STEP、GLB、STL、参数 JSON 和 BOM，可在本地网页预览和修改。它不保证从单张图片恢复真实不可见结构，推断尺寸和细节会记录在结果中。

原有基础场景接口支持长方体、球体和圆柱体，最多 32 个对象，采用米为单位、Z 轴向上的右手坐标系。新的实体 CAD 接口使用毫米，GLB 导出时转换为米。两种接口和各自的验证范围见 [草图与 CAD 说明](docs/sketch-cad.md)。

## 航空发动机结构 Skills · v0.3.0

工作室现可加载八项实际技能资源，识别发动机投影类型、部件族、转子/静子角色、轴向布局、叶片与环道、机匣管路以及遮挡和缺项。技能内容及摘要直接进入同一个本地 9B 视觉模型的请求。透视剖视图使用结构证据图和分段概念 CAD，保留法兰紧固件、弯曲管路与同轴结构的补全记录；正交线稿保留原有测量路径。

选择“航空发动机 · 结构识别与核对”，可对照原图区域、部件表、三维高亮和未确认清单。此流程不会把像素框当作毫米，也不会把增加 skills 说成完成权重训练。被遮挡的数量、真实尺寸和接口仍待核实。使用方式与边界见[发动机 Skills 说明](docs/engine-skills.md)。

## 草图工作室

在已配置 Python 的项目中安装 `.[cad]`，使用 `scripts/enable_vision.py --help` 将经过哈希校验的原始语言 GGUF 与同源投影器导入本地 Ollama，创建 `make3d:9b-vision`。

~~~powershell
python -m pip install -e ".[cad]"
make3d studio --out G:\3DMake\runs\studio --port 8768
~~~

打开 `http://127.0.0.1:8768`，上传草图并补充尺寸或要求。也可以使用命令行：

~~~powershell
make3d sketch examples\sketch-engine.png "按草图生成概念装配，保留可读尺寸和级数，注明推断" --out G:\3DMake\runs\engine
~~~

`examples/sketch-engine.png` 和 `examples/sketch-bracket.png` 是独立创作的合成测试线稿。默认流程由同一个本地视觉模型根据图片选择工具：轴向旋转机械使用紧凑参数配方，其他物体使用通用 CAD 操作。轴系工具按公开规则展开重复部件，原始模型配方、展开后的 CAD 和程序补全假设分别保存。参数 JSON 可通过工作室修改重建，或用 `make3d cad <model.json> --out <folder>` 重新导出。`--workflow cad` 与 `--workflow axial` 可明确选择路径。

## 发动机：完整外观与内部剖视

工作室可一键切换完整外观、内部剖视、正交侧视和进气口前视。新版根据原图测量机匣轮廓、核心轮廓与轴向级位置，并补全连续鼓筒、曲面叶片及概念燃烧室；原有直锥管示例未通过视觉核对，已由新版替换。

![完整外观](examples/generated-engine/exterior.png)

![内部剖视](examples/generated-engine/cutaway.png)

同一份 9B 语言 GGUF 加同源视觉投影器，通过本地 Ollama 重新读取[示例草图](examples/sketch-engine.png)，提出 **2400 mm 总长、1200 mm 直径、4 级压气机和 2 级涡轮**。本次真实图片调用、图像测量和 CAD 导出总耗时约 **165 秒**，原始输出与补全规则分别保存。导出的 251 个实体通过 STEP 和 GLB 回读验证；实体数量仅说明导出完整性。

按各自总长与最大半径归一化后，实际网格的外侧轮廓 IoU 从 **0.8675 提升到 0.9939**，平均径向误差从 **0.1166R 降至 0.0047R**。这些数值只比较此合成线稿的外侧投影，不能当作整体 3D 精度或任意草图成功率。内部鼓筒、叶型与未画出的结构仍采用已披露的概念规则。

[STEP](examples/generated-engine/model.step) · [GLB](examples/generated-engine/model.glb) · [原图测量叠图](examples/generated-engine/profile-overlay.png) · [轮廓误差](examples/generated-engine/silhouette-after.json) · [实际推理](examples/generated-engine/inference.json) · [完整验证范围与复现](docs/engine-resemblance.md)

通用 CAD 草图路径仍为实验功能。留出的支架草图被正确分到通用工具，但模型曾将孔生成正圆柱、把 L 形截面生成矩形，因此该结果未通过草图忠实度检查。能导出有效 STEP 仅证明实体有效；复杂通用草图仍需人工核对。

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
$env:OLLAMA_FLASH_ATTENTION='false'
$env:LLAMA_ARG_IMAGE_MAX_TOKENS='512'
$env:LLAMA_ARG_IMAGE_MIN_TOKENS='64'
$env:LLAMA_ARG_MTMD_BATCH_MAX_TOKENS='512'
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
