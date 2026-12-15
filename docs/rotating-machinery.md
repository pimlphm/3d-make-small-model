# 3D Maker 旋转机械工作台

## 使用方式

打开工作台，默认是空白画布。选择一种输入方式。

- **机型库**　从左上角下拉框选机型，点“生成示例”。本地几何程序会创建装配，完成转静间隙检查、轴系动力学和工程图。这个入口不需要模型权重。
- **导入图片**　保持“自动识别机型”，拖入或粘贴单张 PNG、JPEG。清晰的阶梯轴侧视图和部分径向重复轮廓可直接拟合。整机和复杂图片需要本地视觉模型。识别有误时，保留原图，指定机型并点“按此机型重建”。
- **导入 DXF**　轴系入口接受有单位的单一闭合阶梯外轮廓，详见 [双盘示例](../examples/rotors)。多视图装配图不适用于这个入口。

清空只重置视图，已完成的任务保留在所选输出目录。模型、工程图和仿真共享同一任务的几何和部件清单。

## 七种新增装配

下表为 v0.4.0 默认机型库实跑结果。每个模型均完成 STEP 实体回读、33 节点等效轴系建模、非平衡响应和启停时程计算。表中转速仅为示例扫速的上界，不能作为设备的额定转速或安全限值。

| 机型 | 可核对的构型 | 实体数 | 示例转速上界 / rpm |
| --- | --- | ---: | ---: |
| [蒸汽轮机](machines/steam_turbine.png) | 4 级动静叶、隔板、汽缸、进排汽腔、级间法兰 | 274 | 3,000 |
| [涡轮增压器](machines/turbocharger.png) | 共轴冷热端，8 片压气叶片和 11 片热端叶片，双蜗壳及中间轴承 | 68 | 60,000 |
| [离心鼓风机](machines/centrifugal_blower.png) | 12 片后弯叶片、进风口、蜗壳、矩形出口 | 30 | 2,900 |
| [贯流风机](machines/crossflow_fan.png) | 长筒叶轮、两段各 30 片的叶笼、中环与稳流器 | 74 | 1,200 |
| [V 带轮](machines/v_belt_pulley.png) | 3 道 V 槽、轮缘、轮腹、轮毂和轴承 | 8 | 1,800 |
| [辐条飞轮](machines/flywheel.png) | 6 根弧形轮辐、厚轮缘、轮毂和主轴 | 13 | 1,500 |
| [弹性柱销联轴器](machines/pin_coupling.png) | 两个半联轴器、6 组柱销与弹性套、等效轴 | 31 | 1,500 |

![蒸汽轮机剖视](machines/steam_turbine.png)

![增压器剖视](machines/turbocharger.png)

原有工业燃气轮机、离心泵、离心压缩机、电动机、轴流风机也能从机型库直接创建。涡扇发动机、独立叶排、阶梯轴、轴盘转子、正视叶轮、齿轮及法兰另有专用工作流。

## 工程图

进入“工程图”可切换总图、代表零件和轴向断面，点击缩略图放大。修改图签和加工要求后，下载当前版本的 DXF。该文件按毫米在模型空间 1∶1 绘制，尺寸为 DIMENSION 实体。可在二维 CAD 中编辑线、圆、折线、中心线、文字和标注。DXF 的修改不会自动回写三维模型。

同组重复件只出一张代表图，并在图签列出数量。三维复杂曲面用离散边线投影，大型装配为可读性简化了部分隐藏线。轴向断面表示截平面上的轮廓，单件偏离轴线时取包围盒中面的断面。加工要求提供工艺核对项，材料、公差、配合、粗糙度、热处理与平衡等级须由工程人员确认。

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
