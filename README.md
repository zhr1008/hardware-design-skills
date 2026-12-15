# Hardware Design Skills

**用自然语言提出硬件要求，用工程文件和量测结果检查设计。** 在 Codex 里用 `$hardware` 统筹整板工作，也可以直接调用 [48 项技能](#48-项技能速览)中的一项。单查料号、计算阻值、按既定接线画图都可以就地结束。

[快速开始](#快速开始) · [架构总图](docs/architecture/hardware-design-skills.png) · [分工](#架构与分工) · [分模块图解](docs/architecture-guide.md) · [技能目录](docs/skill-catalog.md) · [运行环境](docs/backends.md) · [更新记录](CHANGELOG.md)

[![单项任务直接交付。复杂任务从可测要求出发，经知识查证、方案实现和独立复验，按证据回到受影响的设计环节。](docs/architecture/hardware-design-skills.png)](docs/architecture-guide.md)

> 本页说明 **`main` 主分支**。[下载主分支源码](https://github.com/zhr1008/hardware-design-skills/archive/refs/heads/main.zip)可使用下文的新命令。[v0.7.1 发布包](https://github.com/zhr1008/hardware-design-skills/releases/tag/v0.7.1)保留当时的文件，未包含之后的全部功能。

## 快速开始

### 不安装软件，先看一个设计结果

[三频点滤波示例](docs/examples/README.md#从三个频点选出一个电路)给定 50 Ω 源、100 kΩ 负载和三处增益限制，只允许用三个无源件。第一种接法在 100 Hz 仅衰减约 1.20 dB，达不到 12 dB。另一种接法在指定角点的三处增益分别为 **−16.09、−1.91、−18.92 dB**。

为什么三处量测都合格，程序仍返回 `needs_evidence`？试验没有确认量产料号、实际装配和完整的原生规则覆盖。示例给出了电路接法、输入文件、重跑命令和核对每项结论的位置。

### 安装

在解压后的仓库根目录用 Python 3.11 或更新版本运行。先查看计划，再决定是否写入技能目录。

```powershell
python -X utf8 scripts/install_skills.py --dry-run
python -X utf8 scripts/install_skills.py
```

安装器默认写入 `~/.agents/skills`。用 `--target` 选择其他技能目录。已经有同名技能时先比较来源和内容，保留自己的资料与配置。重新打开技能会话后即可使用 `$hardware`。只运行仓库里的 Python 命令可跳过安装。

| 目前有什么 | 可以先做什么 |
| --- | --- |
| 仓库和 Python | 读规则、筛选输入条件、从端口标定推导候选、预览模块复用、检查符合格式的本地记录 |
| 自有资料、模型或器件索引 | 定位同版原页，核对完整型号、封装、参考工程和声明工况 |
| 已配置的 EDA、求解器或 MCP | 取实时资料，生成或核验所选平台的工程，保存原生检查及仿真结果 |
| 已获准使用的设备、样板和工艺资料 | 记录实际测点、工艺和工况，决定能否进入下一阶段 |

公开包不附个人教材全文、向量权重、私有工程、企业标准库或供应商账户。缺少某个后端时可先完成独立步骤。[按任务选依赖](docs/backends.md)

### 先跑一次只读命令

```powershell
python -X utf8 skills/hardware/scripts/design_flow.py infer skills/hardware/assets/port-targets/matrix.json
```

观察 `mapping.AVG`。四个输入 A、B、C、D 的系数各为 0.25。`proposed` 表示已找到候选，器件、图纸和实测仍须另验。还可试 [组合逻辑](skills/hardware/assets/port-targets/logic.json)、[多源多负载](skills/hardware/assets/examples/coupled-ports.json)或[本地工作台](docs/workflows/README.md#使用本地工作台)。

### 查看可选后端

运行 `python -X utf8 skills/hardware/scripts/backend_doctor.py`，核对已声明、已安装、已连接和有实际调用证据的后端。只看到名称或版本时，不推断现场连接状态。[诊断字段](skills/hardware/references/evidence-and-backends.md)

## 在 Codex 里怎么用

从希望收到的结果说起。需要工程文件时写明目标平台、现有版次、允许改什么以及应在哪一步停下。

| 示例请求 | 处理路径和交付 |
| --- | --- |
| “3.3 V GPIO 驱动指示灯，正向压降约 2 V，1 kΩ 换 680 Ω 行吗？” | 直接算得约 1.30 → 1.91 mA，列出带载电压、器件离散和电流限值等待核条件。 |
| “按现有接线画 RC 低通示意图，给 SVG。” | [绘图专项](skills/draw-schemdraw-circuit/SKILL.md)交 Python 源码和示意图。需要可编辑原理图时另指明 EDA。 |
| “只读看这份 AD 工程，找出跨页网络和漏接引脚。” | 从 `.PrjPcb` 核对成员，再读已保存的图。缺编译关系时说明覆盖范围，询问是否升级到现场桥接。 |
| “用 `$hardware` 设计一块双通道采集板，输出 AD 工程副本。不能改原库。” | 先核接收端、供电、允许误差和资料权限。比较接法、筛件，按可用工具生成独立库、图板及回读记录。[AD 与多层板](skills/hardware/references/altium-multilayer.md) |
| “接口板从四层改两层，关键电容换国产。先评估 ECO。” | 判断参考面、保护泄放、有效电容与控制环路的影响，列出受影响变体、需重验项和允许保留的证据。 |
| “ADC 换通道后首笔偏高，延长采样时间会好转。” | 先区分充电建立、前通道残留与量测干扰，再给能区分这些解释的实验。[排障和反证](docs/workflows/README.md#排障与反证) |
| “找 0603 阻容的二供，按 100 块板合计并出 AD 表。” | 先核硬条件、品牌和完整型号，区分零售与装配库存，按真实用量核供货。[器件选型与查料服务](https://github.com/zhr1008/component-sourcing-mcp#readme) |
| “按端子表给装配工位出接线图。” | 对照线束侧与板端视图、针位及配套件，重开导线记录核两端、线号、线径和裁线范围。[工位接线图](skills/hardware/references/wiring-diagrams.md) |
| “冻结前只核 BOM、贴装坐标和生产包，先不要上传。” | 按同一变体核位号、DNP、面别、版本和文件摘要，列阻塞项。本次止于本地核对。 |

## 架构与分工

### 工程任务如何推进

```mermaid
flowchart TD
  Q{"这次要交付什么？"}
  Q -->|明确的单项结果| S["直达专项，核实后交付"]
  Q -->|开放设计、改版或故障| W["工作态<br/>约束、候选、反证与裕量"]
  Q -->|正式交接或放行| F["确认版本、变体和适用契约"]
  W --> R["调用专项并独立读回"]
  R -->|出现反例| W
  R -->|任务止于试验| T["交付候选及尚缺的证据"]
  R -->|需正式结论| F
  F --> A{"assess 核验覆盖"}
  A -->|证据支持| P["交项目负责人签核"]
  A -->|冲突或缺项| I["追溯源头，按影响范围重验"]
  I --> W
```

日常任务无需先建一套 JSON。需要正式跨阶段移交、多变体改版或放行时，才冻结系统契约。单阶段正式审查可以只用现有 `case.json`。签核与执行授权独立核对。[三档工作流程](docs/workflows/README.md) · [工件归属](skills/hardware/references/system-contract.md)

### 实施工具与专项分布

| 工程问题 | 对应入口 | 交给下一步的内容 |
| --- | --- | --- |
| 应该查什么，哪里必须停？ | [hardware](skills/hardware/SKILL.md) | 工况、取舍、反证、证据缺口和可继续的动作 |
| 产品要达到什么效果？ | [plan-electronic-product](skills/plan-electronic-product/SKILL.md) | 可测需求、场景、验收语义与架构说明 |
| 哪一块板、哪个引脚承担它？ | [hardware-solution](skills/hardware-solution/SKILL.md) | 供电、接口、预算和跨板关系 |
| 现有证据够不够？ | [hardware-design-review](skills/hardware-design-review/SKILL.md) | 同版审查发现、独立反例与 Go / Hold / No-Go 建议 |
| 哪个版本获准进入下一阶段？ | [manage-pcba-program](skills/manage-pcba-program/SKILL.md) | 阶段记录、签核来源、失效项和需要复验的变体 |

这五个入口分担决策和交接，其他 43 项技能负责具体工件和验证。`design_flow.py` 负责设计推断、工作态与正式证据检查。`hardware_tool.py` 直接调用固定专项脚本。外部 MCP、EDA 和仪器只执行本次获准的动作。

### 各模块怎么配合

[任务与权限](docs/architecture-guide.md#任务路由与权限) · [系统接口](docs/architecture-guide.md#需求与整板协调) · [知识与审查](docs/architecture-guide.md#工程知识与综合评审) · [选料与 BOM](docs/architecture-guide.md#器件选型与-bom) · [工程库与模型](docs/architecture-guide.md#工程库与模型) · [电路综合](docs/architecture-guide.md#从端口到电路) · [图板与布局](docs/architecture-guide.md#原理图工程库与-pcb) · [仿真](docs/architecture-guide.md#电路仿真) · [机械装配](docs/architecture-guide.md#机械与装配) · [固件与台架](docs/architecture-guide.md#固件与台架) · [接线与线束](docs/architecture-guide.md#接线图与线束) · [制造与下单](docs/architecture-guide.md#制造包与供应商) · [证据与变更](docs/architecture-guide.md#跨模块交接)

### 以一块传感器采集板为例

先把“测得准”换成传感器量程、ADC 接收点、有效采样窗、允许误差和故障条件。用同一组要求比较简单接法与增加缓冲的接法，保留淘汰理由。画板时把滤波器的地回路、测试点、外壳和连接器位置一起交给布局专项。

如果首板换通道后只在第一笔出错，先保留原始波形，再单独改变采集时间或通道次序。若问题跟随的是通道次序，回到输入源和采样配置核对，别先改 BOM。确认改动后，按受影响的接口、板型及测点重新验证。[可复现示例](docs/examples/README.md)

## 48 项技能速览

下表按工程阶段分成 10 个模块，每项技能均可单独调用。点击技能名直达使用说明，输入要求与上下游交接见[完整技能目录](docs/skill-catalog.md)。

### 路由、需求与项目协作

| 技能 | 核心职责 |
| --- | --- |
| [`hardware`](skills/hardware/SKILL.md) | 把任务拆成可验证的工况，挑出需要比较的方案，协调专项取证并决定下一步。 |
| [`plan-electronic-product`](skills/plan-electronic-product/SKILL.md) | 把产品目标、用户场景与成本边界写成可验收的需求和架构说明。 |
| [`hardware-project-library`](skills/hardware-project-library/SKILL.md) | 按功能和工况检索参考工程或模块包，核对来源、文件摘要、复用条件及重验范围。 |
| [`hardware-solution`](skills/hardware-solution/SKILL.md) | 为整板或多板系统分配电源、引脚、时序、机械与故障接口，协调变更。 |
| [`manage-pcba-program`](skills/manage-pcba-program/SKILL.md) | 在 `.pcba-workflow/` 记录版次、阶段和签核，跟踪哪些下游工件需要重新验证。 |

### 电路图、电气设计与综合审查

| 技能 | 核心职责 |
| --- | --- |
| [`draw-schemdraw-circuit`](skills/draw-schemdraw-circuit/SKILL.md) | 用 Schemdraw 将已明确的电路拓扑画成示意图，交付 Python 源码及 SVG 或 PNG。 |
| [`design-and-review-circuit`](skills/design-and-review-circuit/SKILL.md) | 按端口目标比较接法和参数，生成可验证的候选，结合计算、仿真或现有电路定位问题。 |
| [`schematic-analyzer`](skills/schematic-analyzer/SKILL.md) | 从 KiCad 工程或 OrCAD Capture XML 与 Allegro 网表中提取器件、网络、总线、层级和电源树。 |
| [`schematic-humanizer`](skills/schematic-humanizer/SKILL.md) | 按功能重排原生原理图，并用视觉检查和重排前后的脚网对比验证结果。 |
| [`hardware-design-review`](skills/hardware-design-review/SKILL.md) | 汇总同版电路、PCB、BOM、固件与测试证据，给出冻结判定（`Go / Hold / No-Go`）或定位板级故障。 |

### 原生 EDA、元件库与 PCB

| 技能 | 核心职责 |
| --- | --- |
| [`altium-library`](skills/altium-library/SKILL.md) | 核对并制作符号、封装与接线图库，逐脚验证焊盘、配套模型、中文字段及旧库保留情况。 |
| [`altium-schematic-review`](skills/altium-schematic-review/SKILL.md) | 优先从保存的 `.PrjPcb` 与 `.SchDoc` 核对工程成员、引脚与网络、封装引用和器件适用性。 |
| [`altium-pcb-review`](skills/altium-pcb-review/SKILL.md) | 审查已保存板卡的连接、层叠、规则和器件实例，区分板上模型问题与整板导出问题。 |
| [`easyeda-agent`](skills/easyeda-agent/SKILL.md) | 通过嘉立创 EDA 专业版兼容 CLI 和连接器执行获准的原理图或 PCB 编辑，并读回保存结果及适用的 DRC 证据。 |
| [`autodesign`](skills/autodesign/SKILL.md) | 在授权范围内协调目标 EDA 的多步设计会话，并检查实际保存的工程结果。 |
| [`pcb-layout-review`](skills/pcb-layout-review/SKILL.md) | 审查、收尾、迁移或实现 PCB 布局布线，交付原生板或问题清单及连通、几何和规则证据。 |

### 器件选型、Datasheet 与 BOM

| 技能 | 核心职责 |
| --- | --- |
| [`component-sourcing`](skills/component-sourcing/SKILL.md) | 按完整料号或约束查料，比较国产替代与供货条件，需要选型表时从同一份 JSON 生成 HTML 或 Excel。 |
| [`ee-datasheet-master`](skills/ee-datasheet-master/SKILL.md) | 从原厂 PDF 核实参数和引脚，逐字段标注完整 MPN、封装、文档版次、页码和工况。 |
| [`bom-material-archive`](skills/bom-material-archive/SKILL.md) | 将 BOM 转成档案 CSV，复核物料身份、数量以及含板和不含板两份清单的对应关系。 |
| [`qualify-pcba-sourcing`](skills/qualify-pcba-sourcing/SKILL.md) | 把合格的选料、封装、资格及采购时效按变体和位号锁定到 `sourcing-lock.csv`。 |

### 机械、制造包与供应商

| 技能 | 核心职责 |
| --- | --- |
| [`lab-hardware-cad`](skills/lab-hardware-cad/SKILL.md) | 参数化设计夹具、支架和实验硬件，交付 CAD 源码、适用的 STEP/STL/DXF 工件及装配约束。 |
| [`release-pcba-fabrication`](skills/release-pcba-fabrication/SKILL.md) | 整理同版 Gerber、钻孔、BOM/CPL 和图纸，生成 SHA-256 清单并核对 CAM 读回与装配证据。 |
| [`operate-jlcpcb-order`](skills/operate-jlcpcb-order/SKILL.md) | 核对嘉立创 PCB/PCBA 的报价、钢网选项与贴装位置和方向，并按授权推进订单。 |
| [`fictiv`](skills/fictiv/SKILL.md) | 对机械件做本地预检，再按授权处理 Fictiv 的 DFM 反馈、报价或订单。 |

### 固件设计与工具链路由

| 技能 | 核心职责 |
| --- | --- |
| [`embedded-firmware-design`](skills/embedded-firmware-design/SKILL.md) | 依实际引脚、时钟、复位和时序约束实现 MCU 驱动、BSP 或状态机，并把接口变化通知硬件端。 |
| [`embed-ai-tool`](skills/embed-ai-tool/SKILL.md) | 根据工程配置、SDK 和目标板，定位可用的构建、烧录、调试或采集入口。 |
| [`workflow`](skills/workflow/SKILL.md) | 为构建、烧录、监控和调试生成离线步骤预览及缺项清单，供各专项按授权执行。 |

### 固件构建

| 技能 | 核心职责 |
| --- | --- |
| [`build-keil`](skills/build-keil/SKILL.md) | 用 Keil µVision 构建 `.uvprojx` 中的指定目标，记录日志和生成的 AXF、HEX 等产物。 |
| [`build-iar`](skills/build-iar/SKILL.md) | 用 IAR Embedded Workbench 构建 `.ewp` 的指定配置，记录日志、链接映射和目标镜像。 |
| [`build-idf`](skills/build-idf/SKILL.md) | 用 ESP-IDF 构建应用、Bootloader 和分区表，并记录烧录地址的来源。 |
| [`build-cmake`](skills/build-cmake/SKILL.md) | 按项目工具链或 Preset 构建指定 CMake 目标，记录实际配置、日志和产物路径。 |
| [`build-makefile`](skills/build-makefile/SKILL.md) | 核对目标和规则后执行 Makefile 构建，记录退出状态、日志与实际产物。 |
| [`build-platformio`](skills/build-platformio/SKILL.md) | 按 `platformio.ini` 的指定环境构建固件，并记录该环境的构建结果和镜像。 |

### 固件烧录

| 技能 | 核心职责 |
| --- | --- |
| [`flash-keil`](skills/flash-keil/SKILL.md) | 核对镜像、下载器和 Flash 算法后按授权写入设备，记录实际写入、校验和复位结果。 |
| [`flash-idf`](skills/flash-idf/SKILL.md) | 按 ESP-IDF 生成的镜像清单和地址烧录已确认的目标板，记录写入和校验证据。 |
| [`flash-openocd`](skills/flash-openocd/SKILL.md) | 按确认的探针与目标配置用 OpenOCD 写入 Flash，记录校验结果和目标结束状态。 |
| [`flash-jlink`](skills/flash-jlink/SKILL.md) | 核对精确 Device、调试接口、速率和镜像后，用 J-Link Commander 写入并校验。 |
| [`flash-platformio`](skills/flash-platformio/SKILL.md) | 用指定环境的 PlatformIO 上传器写入固件，记录上传结果和实际执行的校验或复位。 |

### 固件与实时故障调试

| 技能 | 核心职责 |
| --- | --- |
| [`debug-gdb-openocd`](skills/debug-gdb-openocd/SKILL.md) | 用同版 ELF 配合 GDB 和 OpenOCD 提取调用栈、寄存器与故障线索。 |
| [`debug-jlink`](skills/debug-jlink/SKILL.md) | 通过 J-Link GDB Server 观测目标运行态，记录获准的调试动作和状态变化。 |
| [`debug-platformio`](skills/debug-platformio/SKILL.md) | 复用项目的 PlatformIO 调试配置，从故障寄存器和调用栈定位源码。 |
| [`rtos-debug`](skills/rtos-debug/SKILL.md) | 结合同版 ELF、RTOS 配置和时序日志，定位任务阻塞、栈溢出、资源竞争或看门狗复位。 |

### 台架、通信协议与测量

| 技能 | 核心职责 |
| --- | --- |
| [`serial-monitor`](skills/serial-monitor/SKILL.md) | 解读串口启动及通信日志，或在授权范围内按指定端口、波特率与时限采集。 |
| [`serial-shell`](skills/serial-shell/SKILL.md) | 向已确认的设备串口发送获准的 Shell 命令，保留原始输入、输出和结束状态。 |
| [`can-debug`](skills/can-debug/SKILL.md) | 解读 CAN/CAN FD 抓包和 DBC 信号映射，按授权监听或发送指定帧。 |
| [`modbus-debug`](skills/modbus-debug/SKILL.md) | 核对 Modbus RTU/TCP 的功能码、寄存器地址、端序和缩放，按授权执行现场读写。 |
| [`logic-analyzer`](skills/logic-analyzer/SKILL.md) | 用数字通道捕获做协议解码和时序核查，按需用已配置的逻辑分析仪采集。 |
| [`visa-debug`](skills/visa-debug/SKILL.md) | 依据仪器手册与实际采样配置分析波形，分清原始读数、物理单位和未校准数据。 |

原生 EDA 按工程格式选择 Altium Designer、嘉立创 EDA 专业版（EasyEDA Pro）或 KiCad。Cadence OrCAD Capture XML 和 Allegro 网表组合可用于只读提取电路结构。具体需要的 CLI、连接器及版本见[运行依赖](docs/backends.md)。

## 工程知识、计算与正式审查

### 按工况找判据

公开包按 **11 个工程域** 导航。**98 条规则**按 9 类主题检索，引用 29 份规则书目。另一套生命周期索引保留 177 个来源编号及版本边界。两套来源可能交叉。阅读原文、执行检查、关闭风险分别记录。

```powershell
python -X utf8 skills/hardware/scripts/knowledge.py status
python -X utf8 skills/hardware/scripts/knowledge.py sources AN2867 --limit 3
python -X utf8 skills/hardware/scripts/knowledge.py rules --domain PCB与EMC --summary
```

[知识体系与资料维护](docs/knowledge/README.md)说明如何接入自己的原件、预处理文字和离线语义索引。没有原件时仍可查规则摘要。日常查询不临时 OCR、不下载模型。

### 选择可复算的验算模型

| 入口 | 适用范围 |
| --- | --- |
| `engineering_checks.py evaluate` | 上拉、分压、热态铜损、测量保护带、钢网、零失效上限、公差链、圆孔与定位台阶配合、S 参数无源性。[九项模型与条件](skills/hardware/references/model-checks.md) |
| `engineering_checks.py adc-settling` 与 `pdn-target` | SAR ADC 一阶建立时间和 PDN 目标阻抗、扫频样本。[工程预算](skills/hardware/references/engineering-budgets.md) |
| `engineering_validation.py` | 区间限值、故障覆盖率、RS-485 支线、稳态结温及圆孔环宽。[五项验算](skills/hardware/references/engineering-verification.md) |

这三组入口共 16 种基础验算。先说明模型和角点能否同时成立，再解释结果。保守包络越界时，先找可达的反例。[用同一条命令比较两个上拉电阻](docs/examples/README.md#计算上拉电阻窗口)

### 读回正式审查证据

用 `--formal` 读取已有 KiCad 报告、制造清单或台架记录时，将执行、写入、核验状态、实际检查、跳过项和工件摘要分开记录。零发现只适用于报告包含的检查。变体、测点、判据或工况发生变化后，使用 `impact` 定位重验范围，按新条件重新取证。[证据层和签核](docs/validation/README.md) · [系统契约](skills/hardware/references/system-contract.md)

## 固定离线工具速查

从仓库根目录运行。第二条使用示例模块附带的 BOM，只检查输入路径并显示计划，不生成档案。

```powershell
python -X utf8 skills/hardware/scripts/hardware_tool.py list --json
python -X utf8 skills/hardware/scripts/hardware_tool.py --plan bom-archive skills/hardware-project-library/assets/module-packs/sar-adc-input/0.1.0/circuit/bom.csv
```

| 工件 | `hardware_tool.py` 的 14 个入口 | 核对内容 |
| --- | --- | --- |
| AD 与接线图 | `ad-saved`、`wiring-label-check` | 保存的工程成员、导线、标注和图纸身份 |
| 库件与装配模型 | `library-link-check`、`board-step-check` | 逐脚对应、嵌入 STEP、板上引用和导出结果 |
| 选型与物料档案 | `selection-export`、`bom-archive`、`bom-batch-check` | 已审选型表、档案转换、批量清单与成对文件 |
| 采购和制造 | `sourcing-lock-check`、`assembly-check`、`release-check` | 采购资格、BOM/CPL 和同版冻结清单 |
| KiCad | `kicad-report-check`、`kicad-native-check` | 读取既有报告或在独立目录运行原生检查 |
| 仿真和台架 | `spice-run`、`bench-check` | 受控网表的量测与带限值的实测记录 |

[固定命令与参数](skills/hardware/references/local-tools.md) · [采购和分批核料](skills/component-sourcing/references/batch-lookup.md)

## 权限怎么划分

| 级别 | 动作范围 |
| --- | --- |
| L0 | 离线读保存件、查规则、分析已有日志或报告。 |
| L1 | 定向读取已获准的活动工程、公开料价与库存。 |
| L2 | 在指定副本或独立目录写文件、后台构建或仿真。 |
| L3 | 写原工程和共享库、抢占前台、模态 DRC、操作设备、主动发帧、向外上传、下单或付款。 |

从 AD 保存件升级到现场桥接、再升级到桌面时分别取得对应授权。明确要求看当前打开的工程可以覆盖本次定向只读。3D 文件和工程默认留在本地，发送给外部服务前须确认文件和接收方。分级是技能的操作规约，系统与工具权限仍由宿主执行。[详细规则](skills/hardware/references/permission-gates.md)

## 仓库结构

- [skills/](skills/) 存放平级技能、脚本、模板与示例输入。批处理和系统编排都从这里加载。
- [docs/](docs/) 提供[分模块图解](docs/architecture-guide.md)、[完整目录](docs/skill-catalog.md)、[依赖表](docs/backends.md)、[工作流程](docs/workflows/README.md)和[实作示例](docs/examples/README.md)。
- [scripts/](scripts/) 负责安装、结构校验与发布扫描。[tests/](tests/) 及两个专项的嵌套测试负责回归。

## 验证与测试

以下命令从 Git 检出目录运行。下载的是源码 ZIP 时，可以做结构检查和测试，跳过需要 Git 历史的 `--tree HEAD` 检查。

```powershell
python -X utf8 -m pip install -r requirements-dev.txt
python -X utf8 scripts/validate_bundle.py
python -X utf8 scripts/check_publication.py --tree HEAD
python -X utf8 -m pytest -ra tests skills/schematic-analyzer/tests skills/hardware-project-library/tests
```

[验证说明](docs/validation/README.md)列出可复算的检查、缺少外部工具时的预期结果和发布前检查。提交树扫描只包含已提交内容。Windows 和 Linux 工作流见 [check-bundle.yml](.github/workflows/check-bundle.yml)。

### 上游原板夹具

Denali 和 E1005_v01 相关测试需要外部原生工程，PDF 和 STEP 无法代替层级、引脚和网络。[夹具结构与复验步骤](docs/validation/README.md#上游原板夹具)

## 许可

自有内容采用 [MIT](LICENSE)。第三方技能、图标和运行工具遵守各自许可。[来源与许可](THIRD_PARTY_NOTICES.md)
