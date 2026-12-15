# 48 项技能目录与交接关系

[工程总图](../README.md#架构与分工) · [模块图解](architecture-guide.md) · [工作流程](workflows/README.md) · [运行依赖](backends.md)

按交付物挑选入口。需要单项结果时直接打开技能名所链接的 `SKILL.md`。整板设计由 `$hardware` 协调，不需要逐个加载下表。正式交接先固定版次与变体，然后只传受影响的要求、证据和允许改动。

[决策与协作 5](#路由需求与阶段协作) · [设计与审查 5](#电路图电气设计与综合审查) · [EDA 与器件库 6](#原生-eda元件库与-pcb) · [选型与 BOM 4](#器件datasheet-与-bom) · [结构与制造 4](#机械结构制造与采购交接) · [固件设计 3](#固件设计工具链选择与协作) · [构建 6](#构建) · [烧录 5](#烧录) · [调试 4](#固件与实时故障调试) · [仪器与总线 6](#台架协议与测量)

| 容易选错的任务 | 入口和停止条件 |
| --- | --- |
| 画示意图、画原生图、只做版面整理 | 已知接线画图用 `draw-schemdraw-circuit`。电气设计用 `design-and-review-circuit`。整理用 `schematic-humanizer` 并比对重排前后的引脚网络。 |
| 审 AD 原理图或 PCB、做全板结论 | 两个 `altium-*-review` 负责各自源件，`hardware-design-review` 汇总同版证据。平台执行交已配置的适配器。 |
| 查一颗料、核二供、建原生库 | 查询和供货证据由 `component-sourcing` 提供。资格由 `qualify-pcba-sourcing` 核定。`altium-library` 接收原厂图与核过的资产。 |
| 从 BOM 入档、出包、发给工厂 | `bom-material-archive` 交档案，`release-pcba-fabrication` 交冻结清单。只有获准的外部操作才进入 `operate-jlcpcb-order` 或 `fictiv`。 |
| 读现有波形、运行现场试验 | 已有记录直接交对应协议或仪器专项。硬件动作另行核定设备、通道、幅值与停止条件。 |

## 路由、需求与阶段协作

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`hardware`](../skills/hardware/SKILL.md) | 协调七种任务与交付深度 | 读目标、原始工件、约束和许可，列出比较方案、需要反证的假设与当前裕量 | 单项可直达专项。正式交接按工况、测点和变体核 `assess`，变更用 `impact` 追溯 |
| [`plan-electronic-product`](../skills/plan-electronic-product/SKILL.md) | 定义产品要求 | 把场景、商业限制和使用环境写成可测的 `product-brief.yaml`，用 `architecture.md` 说明取舍 | 交 `hardware-solution` 分配接口，保留用户需求的原义及测试条件 |
| [`hardware-project-library`](../skills/hardware-project-library/SKILL.md) | 检索参考项目和可复用模块 | 按功能、来源、许可和修订筛选，核模块包摘要、目标工况和证据槽 | 返回是否适用和差异清单。缺参数或改变接口时交 `impact` 定位需重验的内容 |
| [`hardware-solution`](../skills/hardware-solution/SKILL.md) | 协调多板和跨专业接口 | 按需求划分供电、信号、时序、机械和故障边界，将接点落实到板、端口和引脚 | 电路、线束、结构和固件共用同一版接口。冲突回到分配处处理 |
| [`manage-pcba-program`](../skills/manage-pcba-program/SKILL.md) | 记录阶段、失效项与项目签核 | 按同版工件和核验结果更新 `.pcba-workflow/`，记录 `PASS`、`BLOCKED` 或 `USER_REVIEW` | 从评审接收结论，保留批准来源。阶段状态不自动授予工具操作许可 |

## 电路图、电气设计与综合审查

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`draw-schemdraw-circuit`](../skills/draw-schemdraw-circuit/SKILL.md) | 为明确拓扑生成可读电路图 | 输入拓扑、元件和连线要求，通过 Schemdraw 交付 Python 源码和经检查的 SVG 或 PNG | 教程、说明和沟通可在图片结束。需原生 EDA 或仿真时沿用拓扑交给对应流程 |
| [`design-and-review-circuit`](../skills/design-and-review-circuit/SKILL.md) | 选择电路、验证参数并解释反例 | 接收端口行为、可调参数或既定原理图，交付候选网络、模型边界、失败条件与复算结果 | `infer`、`compose`、`realize` 的适用模型和接收负载分别核对。工程交给目标 EDA，样机交台架 |
| [`schematic-analyzer`](../skills/schematic-analyzer/SKILL.md) | 从原理图提取器件、网络、总线与电源树 | 输入受支持的 KiCad 或 Cadence 工程材料，交付网络、器件角色、层级和覆盖证据 | 为电气审查、BSP 和测试准备结构事实，器件规格交由原厂资料核实 |
| [`schematic-humanizer`](../skills/schematic-humanizer/SKILL.md) | 重排原理图，让功能分组和局部连线可读 | 以原生图和已记录脚网为基线，交付重排结果、视觉检查和连接对比 | 电气内容沿用电路设计结论，结果可作为 PCB 分组依据。实际编辑使用选定 EDA 适配器 |
| [`hardware-design-review`](../skills/hardware-design-review/SKILL.md) | 独立复核与故障定位 | 对齐同版电路、布局、料件、固件和实测，给出 Go / Hold / No-Go 建议和仍缺的证据 | 把反例交回源头专项。量测按真实单位、工况及校准情况送入 `bench-check` |

## 原生 EDA、元件库与 PCB

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`altium-library`](../skills/altium-library/SKILL.md) | 管理原生库、配套模型及接线符号 | 给完整型号、尺寸图和受控副本，核真实引脚、焊盘、中文字段、库索引及嵌入 STEP | 交付候选库及旧件保留证据。换壳色、几何与板上实例分别复查 |
| [`altium-schematic-review`](../skills/altium-schematic-review/SKILL.md) | 从保存的 AD 工程追踪电路 | 先核工程成员，再按页、位号、UID 和网络读符号、封装与跨页引用 | 缺编译关系时列缺项。要查未保存状态先取得所需的定向读取许可 |
| [`altium-pcb-review`](../skills/altium-pcb-review/SKILL.md) | 只读定位板级风险 | 从 `.PcbDoc` 核对象、层叠、规则和制造风险。模型问题追到实际位号、Body 及来源 | 库件问题交 `altium-library`，板上放置和几何问题交布局专项，最终导出件独立复验 |
| [`easyeda-agent`](../skills/easyeda-agent/SKILL.md) | 编辑嘉立创 EDA 专业版原理图和 PCB | 输入需求、真实器件数据与工程，通过兼容的 EasyEDA CLI、daemon 与连接器交付已保存文档及连接、几何、DRC 证据 | 跨阶段约束来自电路设计和选型。完整项目按 `hardware-solution` 向 PCB、固件及制造交接 |
| [`autodesign`](../skills/autodesign/SKILL.md) | 按用户请求运行获准的 EDA 设计会话 | 输入目标平台、要求、授权和原生工件，核对当前工具后按实际支持的步骤推进并复核持久化结果 | 先由 `hardware-solution` 定位阶段，使用目标 EDA 的专项和已配置宿主工具完成动作 |
| [`pcb-layout-review`](../skills/pcb-layout-review/SKILL.md) | 布局、布线、迁移与审查 | 输入引脚网表、封装、板框、禁区、叠层和关键网预算，交原生板或定位到对象的问题清单 | 检查连接、几何和回流。明确原生 DRC 的覆盖范围，板框和接口改动回传系统设计 |

## 器件、Datasheet 与 BOM

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`component-sourcing`](../skills/component-sourcing/SKILL.md) | 查准料、筛候选、核渠道 | 接收确切 C 号、完整 MPN 或约束。查库存与数量价，必要时从已核 JSON 导出 AD 表 | 标准库、品牌、身份、配套件与同池用量分别核实。换脚或改变工况交电路和建库重验 |
| [`ee-datasheet-master`](../skills/ee-datasheet-master/SKILL.md) | 从原厂 PDF 取得可追溯的参数和脚位证据 | 入参为精确型号、Datasheet 与问题，输出版本、页码、单位、工况和 min/typ/max | 为电路和固件参数、符号与封装核验、器件资格提供依据。使用可用 PDF 读取路径 |
| [`bom-material-archive`](../skills/bom-material-archive/SKILL.md) | 将 BOM 转为可核对的档案 | 核模板、文字单位、前导零、位号、数量和层级，输出物料档案 CSV 并按独立清单核批次 | 含板与不含板两表应在共同明细上一致。替换物料交采购锁，贴装按同版制造 BOM 复核 |
| [`qualify-pcba-sourcing`](../skills/qualify-pcba-sourcing/SKILL.md) | 冻结采购资格和时效 | 核同版位号、生产变体、技术保证值、封装、生命周期、库存池和订购数量，交 `sourcing-lock.csv` | 报价和库存证据分别到期。装配变更、工厂变化和替换资格沿受影响变体回查 |

## 机械结构、制造与采购交接

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`lab-hardware-cad`](../skills/lab-hardware-cad/SKILL.md) | 用参数化模型设计夹具、支架、适配件和实验硬件 | 输入标准件接口、厂家尺寸和工艺约束，通过可用 CAD 环境交付源码、STEP 及适用的 STL/DXF | 向板级布局提供装配约束。拟制造的机械件按授权交给对应供应商流程 |
| [`release-pcba-fabrication`](../skills/release-pcba-fabrication/SKILL.md) | 冻结同一版 PCB 或 PCBA 包 | 按目标核 Gerber、钻孔、制造 BOM、CPL、DNP 及装配清单，保存 `release-manifest.json` 和哈希 | 独立 CAM、装配方向和工艺条件分别核验。需上传或下单时再交供应商专项 |
| [`operate-jlcpcb-order`](../skills/operate-jlcpcb-order/SKILL.md) | 核对嘉立创 PCB/PCBA 报价、装配预览和用户授权的订单动作 | 输入冻结包、采购资格和工艺选项，输出导入/贴装校验、报价或对应订单记录 | 以制造清单为输入。报价、布置、价格和付款环节分别核对现场条件及授权 |
| [`fictiv`](../skills/fictiv/SKILL.md) | 通过已授权供应商会话处理机械件报价、DFM 和订单 | 输入适用 CAD、材料、精度、工艺及数量，运行本地预检并按权限交付 DFM 反馈、报价或订单证据 | 接收机械设计的经过核对的模型与图纸。上传、结算等动作走 [权限门禁](../skills/hardware/references/permission-gates.md) |

## 固件设计、工具链选择与协作

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`embedded-firmware-design`](../skills/embedded-firmware-design/SKILL.md) | 实现与板级条件匹配的固件 | 核真实引脚、外设复用、复位、默认电平、采样与时序要求，实现 BSP、驱动和状态机 | 指定构建目标并交镜像证据，改脚或改采样配置时通知电路、PCB 和台架 |
| [`embed-ai-tool`](../skills/embed-ai-tool/SKILL.md) | 判断嵌入式工程的实际工具链入口 | 检查项目标志、真实目标、SDK 及环境，交付合适的构建、烧录、调试或采集路径 | 单次任务直接选专项，多步骤用 `workflow` 预览。镜像以摘要和地址布局交接 |
| [`workflow`](../skills/workflow/SKILL.md) | 组织明确请求的构建、烧录、监控和调试步骤 | 输入工程、目标板、镜像、探针或端口，随包脚本只交付离线步骤预览、缺项和只读工件信息 | 实际动作由各构建、烧录、调试或采集技能配相应运行工具执行，每步读回后决定是否继续 |

## 构建

各构建专项使用项目指定的外部工具链，交付构建日志、实际目标、镜像或符号路径。后续写入设备由烧录专项在许可范围内接手。

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`build-keil`](../skills/build-keil/SKILL.md) | 用 µVision 构建指定 Keil 目标 | 输入 `.uvprojx`、目标、编译器和 Pack，交付构建日志及实际 AXF/HEX | 镜像进入对应烧录方法，符号可供调试 |
| [`build-iar`](../skills/build-iar/SKILL.md) | 运行 IAR 的指定工程配置 | 输入 `.ewp`、有效配置和 IAR 工具环境，交付日志、链接映射和目标镜像 | 供所用下载器或适配器继续，调试使用相同版本符号 |
| [`build-idf`](../skills/build-idf/SKILL.md) | 用 ESP-IDF 构建实际工程 | 输入 SDK、目标芯片、分区及构建目录，交付应用、引导程序和分区文件，记录烧录地址来源 | 把生成目录及烧录参数交给 `flash-idf` |
| [`build-cmake`](../skills/build-cmake/SKILL.md) | 生成并构建 CMake 指定目标 | 输入源树、构建树、工具链、预设和目标，交付日志及产物路径 | 产物按实际格式交调试或烧录，身份由构建配置和摘要固定 |
| [`build-makefile`](../skills/build-makefile/SKILL.md) | 执行已核实的 Makefile 目标 | 输入项目规则、目标、变量和工具链，交付退出状态、日志与实际工件 | 为设备动作准备证据。递归和钩子行为在调用前检查 |
| [`build-platformio`](../skills/build-platformio/SKILL.md) | 以指定 PlatformIO 环境构建固件 | 输入 `platformio.ini`、环境、板与框架，交付该环境的构建结果和镜像 | 同环境交 `flash-platformio` 或 `debug-platformio` |

## 烧录

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`flash-keil`](../skills/flash-keil/SKILL.md) | 通过 Keil 的下载方式写入设备 | 核实目标、镜像、调试器、Flash 算法及复位选项，交付实际日志、写入和校验证据 | 接收匹配的 Keil 构建结果，后续运行另取串口或台架证据 |
| [`flash-idf`](../skills/flash-idf/SKILL.md) | 按 ESP-IDF 生成的地址和清单写入板卡 | 输入芯片、目标板、串口、镜像与地址，按授权交付实际写入和校验记录 | 接收 `build-idf` 的产物以及 flash arguments，之后可交串口监控 |
| [`flash-openocd`](../skills/flash-openocd/SKILL.md) | 用 OpenOCD 写入并核验目标 Flash | 输入探针、板/目标配置、镜像、地址和复位行为，交付写入、验证、停止状态 | 镜像由匹配构建生成。用相同芯片和符号继续 GDB/OpenOCD 调试 |
| [`flash-jlink`](../skills/flash-jlink/SKILL.md) | 用 SEGGER J-Link Commander 写入指定镜像 | 输入探针、精确 Device、接口、速度、文件及适用地址，交付写入和验证证据 | 镜像从构建交接，现场调试可接 `debug-jlink` |
| [`flash-platformio`](../skills/flash-platformio/SKILL.md) | 按确定的 PlatformIO 环境和上传器下载 | 输入上传协议、端口或探针、环境和镜像，分别交付构建、校验、复位和启动记录 | 接收 PlatformIO 工件，实际 uploader 的重建及复位行为按授权核对 |

## 固件与实时故障调试

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`debug-gdb-openocd`](../skills/debug-gdb-openocd/SKILL.md) | 用 GDB/OpenOCD 从符号和现场状态定位故障 | 输入匹配 ELF、记录、探针与目标配置，输出回溯、寄存器、故障线索和会话结束状态 | 从构建取符号，现场连接和暂停按授权处理，将证据交固件设计或综合审查 |
| [`debug-jlink`](../skills/debug-jlink/SKILL.md) | 通过 J-Link GDB Server 调试目标 | 输入确认过的板、探针、接口与 ELF，交付指定观测及获准的目标状态变更记录 | 与 J-Link 烧录共用目标识别证据，工件使用对应构建的符号 |
| [`debug-platformio`](../skills/debug-platformio/SKILL.md) | 用项目自带 PlatformIO 调试配置追溯故障 | 输入环境、调试适配器、加载策略和镜像，交付故障寄存器、回溯及代码定位 | 与 PlatformIO 构建和烧录共享环境，现场动作按实际参数核对 |
| [`rtos-debug`](../skills/rtos-debug/SKILL.md) | 分析调度、阻塞、栈、资源和看门狗问题 | 输入同版 ELF、RTOS 配置和按时序对齐的记录，交付可复核的现象和原因证据 | 从调试器、日志或 tracing 获取证据，反馈到固件和综合故障分析 |

## 台架、协议与测量

| 技能 | 用途 | 输入与交付终点 | 交给谁或从谁接收 |
| --- | --- | --- | --- |
| [`serial-monitor`](../skills/serial-monitor/SKILL.md) | 解读串口启动与通信日志，按授权有界采集 | 输入原始日志或已核对端口、波特率、控制线与时限，交付原始字节、时间和解码 | 可在烧录后观察启动，与固件构建版和综合评审对齐 |
| [`serial-shell`](../skills/serial-shell/SKILL.md) | 向已确认设备发送指定串口命令 | 输入端口、Shell 类型、结束符和获准命令，交付原始输入输出及设备结束状态 | 与监控共享端口识别。命令响应和状态作为联调证据 |
| [`can-debug`](../skills/can-debug/SKILL.md) | 分析 CAN/CAN FD 帧并进行获准的监听或发送 | 输入抓包、通道、速率、时间和 DBC，交付帧、周期、错误和未核位域 | 对照硬件接口与固件驱动合同。发送和模式变更单独核对授权 |
| [`modbus-debug`](../skills/modbus-debug/SKILL.md) | 解析 Modbus RTU/TCP 请求和字段映射 | 输入抓包、站号和寄存器手册，交付地址、功能码、异常、端序和缩放证据 | 保存抓包可离线解读。现场读写按实际站点、寄存器和用户许可执行 |
| [`logic-analyzer`](../skills/logic-analyzer/SKILL.md) | 分析数字捕获，按需采集与协议解码 | 输入捕获、通道、电平、采样与触发，交付原始捕获、解码覆盖和时序结果 | 给电路或固件故障分析提供相对时间证据。现场使用已配置的分析仪与软件 |
| [`visa-debug`](../skills/visa-debug/SKILL.md) | 读回仪器与波形证据 | 核对仪器、探头、量程和采样配置，保留原始数据及适用的单位换算 | 缺少前导参数时保留未校准状态。由评审核物理限值，配置变化和输出动作另取许可 |
