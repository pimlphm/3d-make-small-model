# 发动机结构识别 skills

本地视觉模型调用现在加载实际的 `SKILL.md` 内容，结合发动机部件识别、装配关系和证据检查。它们是版本化的推理指导资源，不是新训练权重；原有 9B 语言 GGUF 和同源视觉投影器保持不变。

## 八项技能

| Skill | 参与的判断 |
|---|---|
| `aero-image-routing` | 区分正交剖面、透视剖视、外观照片与未知图像，选择适用的方法 |
| `aero-component-identification` | 识别风扇、中心体、叶栅、核心、机匣、流道及可见管路等部件族 |
| `aero-assembly-topology` | 区分转子—轴与静子—机匣连接，检查核心/旁通关系 |
| `aero-meridional-layout` | 建立轴向、进排气方向和分段布局，区分真实测量与概念比例 |
| `aero-blade-and-annulus` | 区分轴向级数和周向叶片数，检查叶片带与环形流道证据 |
| `aero-casing-and-services` | 区分机匣、展示剖切、法兰、支架与外部管路 |
| `aero-occlusion-and-evidence` | 为部件、关系和尺寸保留 observed / inferred / unknown 状态 |
| `aero-structure-fidelity` | 对照参考图检查可见结构遗漏、错配和仍未确认的部分 |

运行时由 `make3d.skillpack.load_engine_skills(image_kind)` 读取目录中的实际文件，返回选中的 skill ID、短提示词、版本和 SHA-256。原始内容改变后，下一次请求会加载新内容并产生相应摘要。识别记录保存所用的 skill ID 与实际提示词摘要，可检查资源是否真正参与了调用。

9B 模型使用有限部件族检查表输出可见性、图像区域和短证据，避免重复枚举叶片或为每个部件反复输出角色和计量单位。模型的 0–1000 图像框会明确转换为归一化坐标；角色和计数单位由部件类型确定。此识别阶段将数量全部保留为未知，尺寸仅接受可读标注；真实运动和隐藏连接不会被当作观察事实。添加的功能连接先验明确记录为推断，原始回复和协议展开记录分别保留。

八项同时加载约 2600 个字符，运行时硬性上限为 3000 个字符；超过上限会报错，不会悄悄丢掉末尾技能。外观照片不加载内部拓扑和轴向布局技能。未知图像先加载带条件约束的识别技能，不因此获得尺寸测量资格。

## 透视剖视与正交线稿

斜视的发动机剖切渲染包含透视缩短、重叠和遮挡。它不能直接交给原来的水平双侧线稿轮廓提取器，也不能把像素比例当作毫米或真实轴向长度。识别流程先给出部件与证据图，再由受约束的本地 CAD 工具生成概念装配，并保存结构覆盖检查。

清晰、近水平、上下近似对应的正交剖面可进入原有轴系配方与轮廓测量路径；正交分类本身仍不保证每条轮廓可测。已有干净线稿的轮廓指标不能用作透视参考图的还原精度。

## 使用方式

先启动配置好的本地 Ollama，再启动工作室。工作室地址默认为 `http://127.0.0.1:8768/`。

查看实际技能目录：

```powershell
make3d skills
Invoke-RestMethod http://127.0.0.1:8768/api/skills
```

只识别部件、关系和不确定性，不生成几何：

```powershell
make3d engine-recognize G:\drawings\engine-cutaway.png "识别可见部件与连接，注明遮挡和推断" --model make3d:9b-vision --endpoint http://127.0.0.1:11435 --out G:\3DMake\runs\engine-recognition
```

显式使用发动机结构流程并生成概念装配：

```powershell
make3d sketch G:\drawings\engine-cutaway.png "按可见结构建模，列出未确认的部分" --workflow engine --model make3d:9b-vision --endpoint http://127.0.0.1:11435 --out G:\3DMake\runs\engine-structure
```

默认 `--workflow auto` 仍先由本地视觉模型看图选择工具；选为轴向发动机后，进入带 skills 的结构识别流程。`--workflow axial` 保留显式使用原轴系配方的入口；`--workflow cad` 使用通用 CAD 试验流程。

识别结果中，`structure-graph.json` 保存部件、关系与证据状态，`structure-gate.json` 保存未解决的完整性问题，`structure-inference.json` 保存实际本地调用指标与 skill 摘要。生成装配时还保存几何参数、导出验证及 `geometry-coverage.json`，区分哪些部件被表示、哪些没有得到验证。状态字段与概念几何不能替代人工对图复核。

## 安装与存储

技能源文件位于项目的 `skills/`，每个目录包含 `SKILL.md` 和 `manifest.json`。发行 wheel 保留目录层级，安装到当前 Python 前缀的 `share/make3d/skills/`。加载器依次检查显式 `MAKE3D_SKILLS_DIR`、项目环境的 `MAKE3D_HOME/release/skills`、源码目录以及 Python 前缀下的发行数据目录。所有本项目文件和运行目录仍可放在 G 盘；无需在 C 盘复制全局技能。

自定义目录时，使用包含 `catalog.json` 的目录：

```powershell
$env:MAKE3D_SKILLS_DIR='G:\3DMake\release\skills'
make3d skills
```

技能加载只读取受限的数据资源，不执行技能目录中的任意脚本。缺失或损坏的资源会返回错误；显式指定了错误目录时不会静默改用另一个技能包。

## 完整复现的边界

部件识别、结构覆盖、实体有效性和外形相似度是不同的检查。单张图看不到的背面、轴连接、轴承、密封、真实壁厚、冷却通道和精确尺寸，不能因为加载了 skills 就变成已确认信息。图中被遮挡的转子级数与完整周向叶片数也可能无法确定。

因此，本版本不能保证从任意单张图完整重建真实发动机。没有证据的部分必须保留为推断或未知；概念补全不应把完整复现检查改为通过。需要工程级复现时，还应提供多视图、剖面图、尺寸或原始 CAD，并分别核对装配关系、流体域、干涉、气动与制造要求。

用户提供的参考图片和实际运行记录保存在本地，不作为公共示例或训练素材自动发布。概念识别规则的公开来源见[证据参考](../skills/references/engine-evidence.md)。

无效或截断的识别回复会失败，并在运行目录保存 `sketch-failure.json`；不会用预设发动机替换后报告成功。
