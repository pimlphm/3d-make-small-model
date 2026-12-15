# 3D Maker 旋转机械工作台

## 使用方式

打开工作台，默认是空白画布。选择一种输入方式。

- **机型库**　从左上角下拉框选机型，点“生成示例”。本地几何程序会创建装配，完成转静间隙检查、轴系动力学和工程图。这个入口不需要模型权重。
- **导入图片**　保持“自动识别机型”，拖入或粘贴单张 PNG、JPEG。清晰的阶梯轴侧视图和部分径向重复轮廓可直接拟合。整机和复杂图片需要本地视觉模型。识别有误时，保留原图，指定机型并点“按此机型重建”。
- **导入 DXF**　轴系入口接受有单位的单一闭合阶梯外轮廓，详见 [双盘示例](../examples/rotors)。多视图装配图不适用于这个入口。

清空只重置视图，已完成的任务保留在所选输出目录。模型、工程图和仿真共享同一任务的几何和部件清单。

## 机型库

下表为 v0.4.1 默认机型库实跑结果。每个模型均完成 STEP 实体回读、33 节点等效轴系建模、非平衡响应和启停时程计算。表中转速仅为示例扫速的上界，不能作为设备的额定转速或安全限值。

| 机型 | 可核对的构型 | 实体数 | 示例转速上界 / rpm |
| --- | --- | ---: | ---: |
| [蒸汽轮机](machines/steam_turbine.png) | 4 级动静叶、隔板、汽缸、进排汽腔、级间法兰 | 278 | 3,000 |
| [涡轮增压器](machines/turbocharger.png) | 共轴冷热端，8 片压气叶片和 11 片热端叶片，双蜗壳及中间轴承 | 98 | 60,000 |
| [离心鼓风机](machines/centrifugal_blower.png) | 12 片后弯叶片、进风口、蜗壳、矩形出口 | 78 | 2,900 |
| [贯流风机](machines/crossflow_fan.png) | 长筒叶轮、两段各 30 片的叶笼、中环与稳流器 | 127 | 1,200 |
| [V 带轮](machines/v_belt_pulley.png) | 3 道 V 槽、轮缘、轮腹、轮毂和轴承 | 42 | 1,800 |
| [辐条飞轮](machines/flywheel.png) | 6 根弧形轮辐、厚轮缘、轮毂和主轴 | 47 | 1,500 |
| [弹性柱销联轴器](machines/pin_coupling.png) | 两个半联轴器、6 组柱销与弹性套、两根带键槽轴 | 65 | 1,500 |

![蒸汽轮机剖视](machines/steam_turbine.png)

![增压器剖视](machines/turbocharger.png)

原有工业燃气轮机、离心泵、离心压缩机、电动机、轴流风机也能从机型库直接创建。涡扇发动机、独立叶排、阶梯轴、轴盘转子、正视叶轮、齿轮及法兰另有专用工作流。

## 连接复核

v0.4.1 的 12 套默认样机共计 1,301 个 STEP 实体。除上表外，还有[工业燃气轮机](machines/industrial_gas_turbine.png)（286）、[离心泵](machines/centrifugal_pump.png)（76）、[离心压缩机](machines/centrifugal_compressor.png)（83）、[电动机](machines/electric_motor.png)（69）及[轴流风机](machines/axial_fan.png)（52）。重新生成样机即可使用下面的功能，旧任务保留原始几何。

1. 进入“零件”，选中零件组。对于阵列，请继续点击其中一个独立实体。
2. 展开“查看连接”。固定连接列出贴合面积，滚子与滚道列出名义接触线长度。选择相邻零件，视图只保留这两个实体并对准接口。可以旋转、剖视或点“适应”查看两件全貌。
3. 点击“返回总装”。下载 STEP 后仍可单独选择螺母、螺栓、柱销、弹性套、平键等实体。

![电机贯穿螺栓和螺母的局部视图](machines/electric_motor-detail.png)

![柱销与弹性套的局部视图](machines/pin_coupling-detail.png)

**检查方法**　装配导出时在几何副本上进行 [OpenCascade 布尔分割](https://dev.opencascade.org/doc/refman/html/class_b_o_p_algo___builder.html)，按共享面建立连接关系。检查转子组和静止组各自连通，识别重叠体积。单点或单边接触不会作为刚性连接。连续回转座面上的等分叶排按首片核算接口，校验各片中心和相邻片间隙，报告标记为 coaxial_pattern。每台样机两组共 24 个滚子各按内外两处名义线接触核对，按安装位置显示，未模拟滚子自转和保持架运动。

[发布页](https://github.com/pimlphm/3d-make-small-model/releases/tag/v0.4.1) 的 CAD 样例包含 12 个机型目录，每套提供 STEP、GLB、总图、轴向断面及代表零件图。contacts.json 给出导出前的配对依据。根目录 STEP连接抽查.csv 记录回读后的每机 6 对关键贴合面，72 对均有正面积且无相交体积。抽查不涵盖全部接口和滚动线接触。

**适用范围**　检查针对机型库装配在当前姿态的几何。螺纹用公称圆柱包络，未求解螺牙、预紧、摩擦、接触压力或动态变形。轴承和支承仍是装配示意，轴向定位与载荷需另行复核，可参考 [SKF 的轴承套圈定位资料](https://www.skf.com/group/products/super-precision-bearings/principles/bearing-selection-process/bearing-interfaces/axial-location-of-bearing-rings)。独立的涡扇透视草图流程也改进了法兰穿孔、螺栓螺母、外管座和支板的贴合，暂未进行整机连接验证。

## 工程图

进入“工程图”可切换总图、逐个实体的零件图和轴向断面，点击缩略图放大。修改图签和加工要求后，下载当前版本的 DXF。该文件按毫米在模型空间 1∶1 绘制，尺寸为 DIMENSION 实体。可在二维 CAD 中编辑线、圆、折线、中心线、文字和标注。DXF 的修改不会自动回写三维模型。

自 v0.5.0 起同组重复件按装配实体单独投影并编号，图签数量为 1。详见[气泡质检与整机导出](inspection.md)。三维复杂曲面用离散边线投影，大型装配为可读性简化了部分隐藏线。轴向断面表示截平面上的轮廓，单件偏离轴线时取包围盒中面的断面。加工要求提供工艺核对项，材料、公差、配合、粗糙度、热处理与平衡等级须由工程人员确认。

## 数值和识别边界

- 未知尺寸和遮挡部件采用有来源标记的模板补全。清晰的端视图能约束径向轮廓，无法单独确定厚度和轴向扭转。曲辐飞轮、有外环的风扇和带轮容易混淆，先核对轮缘、带槽、自由叶尖和部件表。
- 转子计算将轴离散为梁，部件转动惯量按轴向位置等效。对联轴器使用贯通等效轴。局部叶片应力、弹性套扭转变形、流热耦合与实机性能没有在这个模型中求解。
- 虚拟试车使用设定的支承、阻尼和不平衡激励。启停时程的半步长相对误差超过 2% 或平衡残差超过 10⁻⁶ 时拒绝该结果。数值检查不代替实测或工程审签。
- “矩阵”入口提供另一条计算路径。公开版使用 NumPy、SciPy 实现恒转速线性系统的矩阵指数解和 Newmark 平均加速度积分，适用零初值、单频余弦载荷及独立核定的矩阵。该入口没有把演示装配当成已验证的设备。

## 从脚本调用

先启动本地工作台。下列 PowerShell 示例会在本机创建任务，执行时间取决于机型和计算机配置。

```powershell
$base = 'http://127.0.0.1:8768'
(Invoke-RestMethod "$base/api/machines").families
$job = Invoke-RestMethod "$base/api/machines" -Method Post -ContentType 'application/json' -Body '{"family":"crossflow_fan"}'
do {
    Start-Sleep -Seconds 2
    $job = Invoke-RestMethod "$base/api/jobs/$($job.id)"
} while ($job.status -in @('queued','running'))
if ($job.status -ne 'complete') { throw $job.message }
if (-not $job.result.drawing.dxf) { throw $job.result.drawing_error }
Invoke-WebRequest ($base + $job.result.drawing.dxf) -OutFile 'crossflow.dxf'
```

## 构型参考

- [ebm-papst 贯流风机](https://www.ebmpapst.com/ae/en/newsroom/fanwiki/tangential-blower.html) 和 [离心风机](https://www.ebmpapst.com/au/en/newsroom/fanwiki/centrifugal-fan.html)用于核对叶轮方向及进出风路径。
- [Garrett 增压器工作原理](https://www.garrettmotion.com/es/turbocharger-technology/how-a-turbo-works/basic/)和 [Flender 柱销联轴器](https://www.flender.com/en/Products/Couplings/RUPEX-Pin-and-Bush-Coupling/p/ATN03101)用于核对部件关系。
- [Siemens Energy 蒸汽轮机](https://www.siemens-energy.com/content/siemensenergy-aem/global/en/home/products-services/product-offerings/steam-turbines.html)提供设备类型参考。示例的几何尺寸和工况为项目自行设计的假设值。
