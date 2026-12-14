# 设计时怎样查证、试错和复用经验

先说明会改变哪项工程决定，再带着问题查原件。以“光电流前端带宽不够”为例，盲目减反馈电容能提高反馈极点，也可能破坏稳定性。要先弄清输入电容总和与放大器带宽，再决定改探测器、改补偿还是分级。测量边界与成本一起比较。

## 选对入口

| 任务 | 第一次操作 | 何时停止或深入 |
|---|---|---|
| 单项查料、纯计算、已给接线的图、低风险小改 | 原专项直接完成 | 不启动向量模型、模块检索或完整工程流程 |
| 明确料号、文档号、标准或版次 | 核原厂、完整后缀、封装或分册。按精确编号查询 | 不用语义近邻填错版缺口，资料缺失则保留待证 |
| 开放设计、审查或排障 | 一次 `start <模式> --work --compact --intent "工况和现象"`，看 `knowledge_screen`、`next_study` 和 `loop` | 原页用于决定，经验用于提出反例。缺输入列最少量待核项，普通推进允许说明假设 |
| 没有相同表述或跨专业 | 精确入口未命中时，本地模型自动补查最多三条。无合适专题或解释接近时，可能另给一条教材线索 | 未覆盖工况时由设计者提炼物理假设，用 `knowledge.py semantic "对象 变化条件 可能机理" --limit 5` 查原文。相似度不代替身份、条款或门禁 |
| 复验或跨阶段交接 | 对上次工况重算、核原件与实际保存件 | 回执与原页、板卡或工况不一致时停止复用。正式 ECO 继续走 impact，签核与操作权限分开 |

原件、预提取文字与页码随个人资料库保存。**日常检索不运行 OCR，不训练或重建索引，不联网拉模型。** 图片缺文字就指出需要目视的物理页。用 `render-page` 打开已知页只做渲染。只在维护窗口补录缺页。精确入口可继续使用没有模型的公开安装。

## 原话没有命中时怎样补查

原词不足时将观察拆成对象、扰动、后果。先用多条独立线索，必要时只做一次本地向量补查，并重开所指原页。一个已核原页和一个实际线索只能提出待证方向。核对 `knowledge_screen.mechanism` 的其他解释、干预和否证条件，或用[独立观测表](coupled-design.md)做定量对照。没有可用机理时优先区分被测系统与测量回路，绝不把相似度转成结论。

### 自主补证边界

1. 自动补查仅面向已授权的本地原件与预处理文字。证据不足时 `knowledge_gap` 给出中英文检索词和下一步。用 `scripts/evidence_intake.py search 探头 接地` 补查同版英文原页。未装可选库时保留线索，结果为空就明说。仅有图片或目录不作阈值证据。
2. 需要新资料时，先用公开术语查原厂、课程或论文。不得将私有原理图、型号清单或现场数据带出。核实适用条件、是否允许留存及正文后，维护者用 `prepare PDF --sha256 HASH --url URL --publisher 作者 --edition 版次 --output 新候选目录`。此操作显式提取 PDF 文字，不运行 OCR。
3. 用 `propose 候选目录 --sha256 HASH --page 物理页 --question 问题 --claim 待证判断 --boundary 不适用范围` 生成候选卡。独立复核原图、版本、原文和反例，再更新批准目录。候选不能自行批准。已核版本可 `stage 候选目录 --key 条目 --output 新暂存根`。重复资料不再导入，缺页或原件变动停止复用。检索以 `build-search --output 新索引.json` 在维护期生成，核对后才切换。摘要和附件都在技能内，正常任务不依赖资料原目录。

### 哪些知识改变了行动

- [MIT 6.002 第三讲](https://ocw.mit.edu/courses/6-002-circuits-and-electronics-spring-2007/df73726c98a62c33e1d23bf382ceab20_6_0022007L03.pdf)用于等效源叠加和带载复核。[Jim Williams AN47](https://www.analog.com/media/en/technical-documentation/application-notes/an47fa.pdf)提醒测量链本身可能改变波形。[TI SBAA531](https://www.ti.com/lit/pdf/SBAA531)约束动态采样模型的使用范围，静态负载不能证明 ADC 实际建立。
- [问题分解研究](https://arxiv.org/abs/2507.00355)、[CRAG](https://arxiv.org/abs/2401.15884) 和[主动检索研究](https://arxiv.org/abs/2305.06983)启发了按问题拆解、查证失效和缺口补查分流。自动补查仍限本地。
- [Chain-of-Verification](https://arxiv.org/abs/2309.11495)、[AnalogXpert](https://arxiv.org/abs/2412.19824) 与 [AutoCkt](https://github.com/ksettaluri6/AutoCkt)用于设计独立验证、有限候选比较和仿真反馈。这些工作提供方法参考，未在此训练模型或引入外部平台。

仍会影响方案的未知问题，由设计者先写一个能被实验推翻的物理假设，按“工程对象 + 变化条件 + 可能机理”补查一次。保留原话和另一种解释。**不要让使用者先说出术语，不用反复重跑工作态。**

例如，光电读出“加线以后起伏”可以先查“运放 缆线 容性负载 稳定性”。再区分输入结电容、输出负载和测量回路三个位置。只改变其中一个条件，给出支持和推翻该假设的相反预期。新查到的章节提供模型与实验建议，不能把提出的原因写成已证实故障。

命令行和工作台“按问题找”都先检查已核专题页与现有物理机理词组，再给语义近邻。需要一条决定性的定位时可用 `--limit 1`。专题页已满足请求条数就不启动编码器。若仍无对口原文，按具体章节、规格页、工程样板或测量缺口处理，保留未知。

## 先确认模型能否用

看 `knowledge_screen.excluded_methods`。若传感器是光敏电阻或光敏三极管，先列分压或集电极负载方程。若比较器是同相或窗口结构，按每个翻转前的输出状态重列正反馈支路。若低通要求增益为 2 或另有 Q 目标，先分配级间增益并求目标传递函数。三者都不能直接套用下列窄模型。用户明确要求对照某文号时仍可读原件，有 `scope_conflict` 的页只用于比较。输入未说明拓扑时，推荐只给假设和最少缺参，不能擅填教学值当作实际设计输入。

## 三个会改变选型或拓扑的例子

### 从传感电流到跨阻放大

输入电流单向且虚地有效时，依据最小输出跨度和从偏置到保证线性输出的净余量反推 Rf。直流误差预算还需包含暗电流、偏置、漏电、失调和温漂。另查零电流时输出低端是否越界。低频准确度、噪声或驱动约束不够时应比较分级架构。

以 [TI SBOA220B 第 1–2 页](https://www.ti.com/lit/an/sboa220b/sboa220b.pdf) 为模型依据。在 SI 单位下，反馈极点要求 Cf ≤ 1/(2πRf·f目标)，单主极点初筛要求 GBW > (Ci+Cf)/(2πRf·Cf²)。下界用最小 Rf 和最小总反馈电容，频带上界用最大 Rf 和最大总反馈电容。对标称值反算时还要扣除反馈寄生，计入偏差。**原页步骤 3 的 11、2、1 pF 分项实际为 14 pF，页面合计写作 13 pF。** 项目取已核实的分量，不能沿抄示例。先看器件手册是否已经把几个电容合并计量。

当上下界无交集，先减输入寄生、改放大器或重配跨阻与后级增益。大面积探测器还可比较《电子学的艺术》上册图 8.87 的处理方法，另核偏置和噪声。该图的复合结构超出单运放模型。反馈极点不等于实测全链路带宽或相位裕量。

### 反相比较器的双门限

参阅 [TI SNOA997A 第 1–3 页](https://www.ti.com/lit/ab/snoa997a/snoa997a.pdf)。输入上升翻低之前，输出为高。输入下降翻高之前，输出为低。按正反馈节点的三个支路写 KCL。开漏释放时反馈路径是上拉和反馈电阻的串联，翻转后用有保证的低电平。推挽输出指定 `pull_k=0`，不能拿零欧把电源短接到开漏管。

先检查《电子学的艺术》上册图 4.31、4.32 的慢过零情况，再用《新概念模拟电路》图 Section113-10 区分内部迟滞、外部正反馈和延迟。分开计算两门限的电源及电阻角点。若只有两条独立包络重叠，先重算共同工况，不能宣称电路一定会抖动。外部负载将分走上拉电流时要重新列节点方程。

### 单位增益二阶低通

[TI SBOA226 第 1–3 页](https://www.ti.com/lit/an/sboa226/sboa226.pdf) 用 C1 表示反馈电容，《运算放大器权威指南》第 3 版图 20-16 用 C2 表示同一支路。**按连接定义 Cf 和 Cg**，不要按编号替换。

~~~text
IN -- Rs -- R1 -- A -- R2 -- B -- [buffer] -- OUT
                  |          |                 |
                  |          Cg                |
                  |          |                 |
                  |        AC_REF              |
                  +----------- Cf -------------+
~~~

Cf 从 A 接输出，与 B 和 Cg 不相连。Cg 只接 B 与交流参考。令 Ra=R1+Rs、Rb=R2。自然频率 f0=1/(2π√(Ra·Rb·Cf·Cg))，Q=√(Ra·Rb·Cf/Cg)/(Ra+Rb)。只有在 Q=1/√2 时 f0 与 −3 dB 点重合。计算器先求连续包络，再检查可达角点。只有包络越界时保留待核。原厂示例的 100 倍 GBW 只用于判断需要更精细模型的情形。详见 [TI SLOA049D 第 16–17 页](https://www.ti.com/lit/an/sloa049d/sloa049d.pdf) 的高频非理想响应，另做容性负载、噪声、偏置与大信号瞬态核查。

## 运行一组前后对照

从硬件技能目录执行。参数是合成的设计需求，不能当作实物记录。其他两条方法可先用 `--study hysteresis` 或 `--study sk-lowpass` 查看缺项。真实输入不加 `--example`。每次输出都用新文件或新目录。

~~~powershell
python -B -X utf8 scripts/design_flow.py start design --compact --work --intent "光电二极管跨阻放大" --study tia-stage --value imax_ua=3.1 --value span_req=2.6 --value headroom=2.85 --value dc_err_mv=12 --value cj_pf=53 --value cd_pf=4 --value ccm_pf=2 --value stray_pf=6 --value cf_min_pf=0.1 --value cf_max_pf=0.4 --value gbw_khz=600 --value band_khz=38 --value rtol=1 --value ctol=5 --save-work before.json
python -B -X utf8 scripts/design_flow.py start design --compact --work --intent "光电二极管跨阻放大" --previous-work before.json --value gbw_khz=6000 --save-work after.json
python -B -X utf8 scripts/design_flow.py experiment before.json --ngspice-cli $ngspice --output-dir run-before
python -B -X utf8 scripts/design_flow.py experiment after.json --ngspice-cli $ngspice --output-dir run-after
python -B -X utf8 scripts/design_flow.py lesson-candidate --before before.json --after after.json --before-run run-before --after-run run-after
~~~

`$ngspice` 是已核实的本机 ngspice 可执行文件。仿真使用新建网表和已有受控运行器，只验证选定候选的电路方程。跨阻与低通用有限开环直流增益 100000、单主极点的交流模型。比较器在直流角点用独立电阻网络检验两态。看 `candidate_screen` 和 `model_agreement` 两个独立结果。被淘汰的方案也可能与仿真完全吻合。候选只搜索邻近标称值，未找到不代表全局无解。选实料继续交给 component-sourcing 复核，适用资格满足后再按国产品牌、渠道、库存和二供取舍。

## 把样板当成可推翻的参考

在 `knowledge_screen.experience` 下查 `book_pages`、`examples` 和 `lessons`。安装了核过的原件后，`saved_observation_rechecked` 表示本次重核了公开原件、页码、包、项目成员及入库时生成的几何结果，不表示重跑原生 EDA。缺原件只给方法和官方来源。

**区分图板版本与报告版本。** 资料中的 `edition` 表示指导文件。工程的 `cad_revision` 分开报告同一 `.PrjPcb` 中的 `SCH_Rev` 和 `PCB_Rev`。仅在项目及其附件指纹符合清单时引用，缺字段或同一字段冲突时保留未知，不按 ZIP 日期或文档版次猜测。图板换版应从原始文件重新测量。

PoE 同一份手册可能包含供电端 PSE 和受电端 PD 两套工程。明确角色时只沿对应工程查证与安排实验。只说网口差分、PHY 与磁件，或要求比较两端时，保留两组线索并标出归属。USB PD 不能据此套用以太网样板。

| 工程 | 原厂 CAD 包 | 原理图 / PCB | 参考文件 |
|---|---|---|---|
| PMP22800 | [TIDMAL5](https://www.ti.com/lit/zip/TIDMAL5) | A / A | [TIDT291](https://www.ti.com/lit/pdf/TIDT291) |
| PMP41015 | [TIDMD66](https://www.ti.com/lit/zip/TIDMD66) | E1 / E1 | [TIDT368](https://www.ti.com/lit/pdf/TIDT368) |
| TIDA-00308 | [TIDRB55](https://www.ti.com/lit/zip/TIDRB55) | E2 / E2 | [TIDU541A](https://www.ti.com/lit/pdf/TIDU541) |
| TIDA-010046 受电与供电两套 | [TIDM264](https://www.ti.com/lit/zip/TIDM264) | 分别为 E1 / E1 | [TIDUES1A](https://www.ti.com/lit/pdf/TIDUES1) |
| TIDA-01568 | [TIDRWC3](https://www.ti.com/lit/zip/TIDRWC3) | E1 / E1 | [TIDUDT4A](https://www.ti.com/lit/pdf/TIDUDT4) |

| 对象 | 从哪处追踪 | 移植前要推翻什么 |
|---|---|---|
| [PMP22800](https://www.ti.com/tool/PMP22800) | 主反激环路与后级分压反馈分开，核局部旁路与反馈的接收脚 | 测试报告中的稳定性只属于给定输入和负载 |
| [PMP41015](https://www.ti.com/tool/PMP41015) | 看次级供电输入电容、BOOT、SW 和 FB 各自的物理位置 | 铜面积、中心距、回路电感和 EMI 不能相互替代 |
| [TIDA-00308](https://www.ti.com/tool/TIDA-00308) | 分别找隔离两侧去耦及返回脚，沿实际铜边查全层 | 焊盘中心距不证明绝缘。普通地缝的连接方法不能直接跨隔离栅 |
| [TIDA-010046](https://www.ti.com/tool/TIDA-010046) 受电端和供电端 | 按 TIDUES1A 表 7–10 核四段通道及极性，包含圆弧 | 不能只加直线路径。保护件焊盘或分叉可能改变端到端定义 |
| [TIDA-01568](https://www.ti.com/tool/TIDA-01568) | 查 TIDUDT4A 第 25–27 页六层参考关系，区分 DDR 时钟和字节组 | 不把样板的长度差当成新接口时序预算 |

从技能目录用 `python -B -X utf8 ../pcb-layout-review/scripts/reference_geometry.py "<保存的板.PcbDoc>" --net TD_P --net TD_N --between U5.11 T2.1` 重新量取。每个网络只统计保存文件中独立的铜直线和圆弧，含支路，另列孔数及实际出现的层，不计焊盘、孔桶和覆铜面积。配合 `hardware_tool.py ad-saved` 验证工程成员。四层或六层的设计输入可将去耦两端分别写到 `board.placement_budget.bypass_mm` 和 `bypass_return_mm`，单位 mm。有更严的显式近邻约束时保留更严值。未给回脚预算时不自动新增回脚限制。对于已识别的去耦供电臂或串联隔离电阻，若未声明对应预算也没有既有近邻约束，沿用 6.0 mm 的 `prototype_assumption` 参与试排和 `within` 检查。它不能代替原厂限值或作为量产合格依据。仍须查实际回流、环路和地分割。

## 经验怎样进入下一次决策

- 审查和排障先按对象、症状或实际电路结构选经验，执行 `loop.challenge` 中能区分原因的验证。回读 `knowledge-ledger.json` 看实际执行与剩余缺口。未获验证的猜测留在当前工程内。
- 这三种模拟实验使用 `lesson-candidate` 提取复验候选。它检查同一目标、前后快照、同一基线、只改变一个允许输入，以及前后网表、原生日志和原件。重新综合可能同时改变离散候选，不能把对照当成单因果实板实验。
- 其他现场问题沿用专项原始数据和复测报告。布局经验先在项目内用 [记录脚本](../../pcb-layout-review/scripts/record_lesson.py) 留下。复核可迁移条件后，才把触发、反例、纠正动作、区分实验、证据等级和失效条件加入 [共享经验](../assets/engineering-experience.json)。不得复制项目答案、客户数据或实测数值当通用门槛。
- 经验和语义建议都不改正式门禁。当前项目的真实证据可推翻经验。见 [离线语义库维护](semantic-maintenance.md)。
