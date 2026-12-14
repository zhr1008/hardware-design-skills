---
name: hardware
description: "负责硬件规划、设计、深度审查、ECO、仿真验收、Bring-up 和制造放行。装配接线图、端子针表及原生多板／线束交付也从此处选择规则。主动按项目证据和最坏工况作工程取舍，调度专项并验收。查料、单点计算和只读报告可直接进入专项。"
---

# 硬件设计

**未知问题与工程经验。** 用 `start <mode> --work --compact --intent "原话"`，先核型号、版本和工况。看 `knowledge_screen` 下的 `mechanism`、`experience` 与 `knowledge_gap`，主动找一个竞争解释和一个能推翻首选解释的实验。有多点数据时加 `--probe`。证据不足按[原始资料与试验](references/knowledge-in-design.md)补查。日常不做 OCR、下载或重建索引。查料、单算式、给定接线画图及低风险小改直达。

**从端口行为开始。** 单组标定或真值表先用 [infer](references/port-synthesis.md)。多路共享信号源、不同接收负载与带宽时核线性前提，按[联合综合](references/coupled-design.md)用 `compose` 联算、重放旧方案并验未改通道。无适用模型时分域求解，明确接口、保留反例，再交 `realize` 处理实际选料和工程。只有保存态证据时不得写成实板或 AD 原生编译通过。

**AD 与多层工程。** AD 是本机首选正向交付。先依照[原生格式项目与多层板](references/altium-multilayer.md)取证，用 `realize --board --altium` 或 `project-ad` 生成项目副本。由物理图贯通选型、封装、引脚、信号层和真实回读。工作态核当前工况、适用来源和反例。读 `knowledge-ledger.json`，将仅查到、已执行、已否决、还缺台架证据的内容分开报告。现场操作另行核权。

**开放式正向设计。** 先把接口责任、工况、故障态和可调边界变成可证伪的设计输入，原件和模块复用仍按原授权。涉及选型、建库、原生绘图或试验时，按[同一份引脚数据推进设计](references/design-realization.md)调用 `design_flow.py realize`。可组合目标、已知接线和未定参数。主动比较失败项及最小改动，封装、仿真和实物的证据要分开。已有两类功能样图继续用 `prototype`。单查料、单算式、确定接线绘图及只读格式转换直接走专项。

$hardware 持有需求、工程判断、跨域影响及交付验收。专项实施或取证，项目状态保存批准和版本，后端只承担实际操作。可独立使用，也可接在全局 `routing-skills` 之后。

## 电气接线与机械装配

整机工位接线图、装配端子表、接线图库和多板线束，先读[电气接线图与线束交付](references/wiring-diagrams.md)。先按图纸用途选产物，再从同版端点依据派发。接线图库交 `altium-library`，目标 EDA 负责原生图纸的写入和保存态回读。只建库或只读审查时在指定产物处停止。

硬件零件建模、板壳与多板装配用工件匹配的本地 CAD。已安装且适用时走 `text-to-cad:cad`，用户指定原生工具或格式时按项目要求。复用已核板框、孔位、器件坐标和原厂 STEP；区分名义几何、暂估占位和公差。间隙与干涉从实体检查，交付 STEP 重开导出件核尺寸和装配位置。涉及前台或模型外发按权限门禁单独处理。

替换整机装配的板或零件时，核输入 PCB／STEP 版次、无效实体、变更后配合与干涉；静态间隙与插拔、维护、线束转向分别核。

## 主动工程流程

**复杂任务一次取证。** 按 [工程工作态](references/engineering-work.md) 在下方启动命令上加 `--work`，一次返回原书页、原厂实例、备选、反证和专项责任。先提取会改变决定的模型条件或电路接法，再据此计算、读回工件和修正。已取同版原页不重复检索。选料先过技术和装配门槛，同等条件优先有品牌依据、在售渠道和足量现货的国产件。需要交互时用 `scripts/workbench.py`，日常不自动生成页面。

**从计算推进到可复验的设计。** `next_study` 给最相关联算的假设与缺参。先核物理边界，再按[联算与出图](references/working-design-loop.md)反求可调范围，交叉验证候选。修改后带 `--previous-work` 算差异。需要操作界面时从技能目录运行 `python -B -X utf8 scripts/workbench.py --serve`。保存态图纸、计算、实物证据分别核对。

**按风险半径和可逆性匹配查证深度。** 既有拓扑和用途明确、影响限于单一局部、无跨域耦合且能快速定量闭合的参数微调，直接给改前改后数值、计算条件和决定能否采用的器件边界。指示灯限流、普通上下拉和简单分压可走此入口；仅对能改变结论的缺项做定向核对，或给出明确的条件结论。跨域连锁、隐蔽失效、不可逆投入、正式 ECO 及放行按下方流程展开，验证受影响边界并闭环。 [早停与升级条件](references/design-workflow.md#低风险局部参数微调)

**先守底线，再控复杂度。** 安全、器件额定与工作区边界、核心性能和合规要求是方案准入条件。删减必要保护、侵占安全裕量或以软件代替必要硬保护均使方案失去资格。满足同等硬约束和核心指标时，优先采用链路更短、复用或集成度更高、失效面更小的方案；新增层级、辅助系统、器件种类、特殊工艺或校准调试依赖须说明简洁方案卡在哪项具体边界，以及新增部分的代价。 [架构取舍原则](references/design-workflow.md#先守底线再控复杂度)

按交付目标选择 `plan/design/review/eco/verify/bringup/release`，先定深度。

- **直接任务**。精确查料、单点计算、既定接线绘图和低风险局部改值直接交付。按需用专项，不启动工程编排、不查模块、不建 case 或契约。
- **工作态设计、审查与排障**。在当前任务内记五项：目标和工况、候选与剪枝理由、决定性假设及反证、已获证据与裕量、下一步或回溯点。用这五项驱动下一次计算、独立读回或区分实验，更新受影响条目即可。
- **正式跨阶段交接、多变体 ECO、放行**。按[契约和交接](references/system-contract.md)冻结共享事实，复用 case、`assess`、`impact`。单阶段正式审查沿原 case 合同。技术证据、项目签核与 L0–L3 操作授权分别核对。

提交方案或关项前主动找一个最可能推翻结论的可达条件，用独立工件或方法核对。若已有反例，先核对象和工况，再回到被推翻的参数、接口分配或拓扑，并标记相关下游证据重验。仅改变尚可调整的对象，不在无新增信息时重复试验。专项接收与回传用[一页协议](references/system-contract.md#派发和回传)。

1. **确定交付范围和工况**。锁定允许来源、当前版次与拟交付物。筛正常极限、状态转移、环境/寄生、故障与生产/测量。独立设计用给定规格和允许的知识，仅在授权且必要时查旧工程。
2. **先展开风险，再比较可行方案**。工作态用 [design_flow.py](scripts/design_flow.py) `start <mode> --compact --intent "任务目标"` 一次取得检查与规则摘要。只补确定适用的原型，不为同一工况重跑启动。沿基础理论、设计参考和工程案例核对能改变判断的条件与反例。先核安全、额定、不可逆故障和制造硬冲突，再比较可行方案的成立条件、代价、可测性和反证条件。用户已锁定拓扑时核其适用性。 [工程知识地图](references/knowledge-map.md)
3. **选定后沿实际路径核验**。由输入或能源端追到负载或接收引脚，并追踪返回路径、正常和故障电流及掉电状态。多通道逐路核对。正文库可用且原页能改变判断时，将需查项合并进一次 `basis`。如果 `knowledge_route.catalogue_status=not_configured`，复用 `candidate_rules` 和随包参考，避免为已见摘要再跑 `basis`，并注明正文缺口。信号采集按[端口到 ADC 的接法与判据](references/design-workflow.md#从端口到接收引脚)，动态或寄生改变结论时按[模型升级](references/design-workflow.md#模型升级与反证)补证。非关键缺项带有界假设继续。
4. **执行和回流**。给专项工件身份、工况、目标产物、判据与许可。用已有脚本验证，读回不同证据层。ECO 用 `impact` 标出失效结论；排障保留竞争假设、伪影和最小区分实验；制造区分冻结、预检与实体放行。正式交付运行 `assess`，项目签核和 L0–L3 授权另核。

具体命令、实用设计判据、正式工件和验证见 [工程决策与交接](references/design-workflow.md)。已有有效证据按版次和工况复用。

`--prototype` 合法值为 `adc-front-end`、`switching-power`、`ldo`、`high-current`、`isolation`、`high-speed`、`mixed-signal-mcu`、`battery-hotplug`、`motor-inductive`、`open-drain-bus`、`multi-supply`、`manufacturing`。机壳等未列类型用 `--intent` 说明实际对象与风险。

将 `required_checks` 和适用 `branches` 的阶段行动落实成决定、验收判据或缺证。按实际工况及工件核对。正式交接用父检查记录真实覆盖项，同一检查出一条结论。见[高风险分支与阶段证据](references/design-workflow.md#高风险分支与阶段证据)。

测试大纲和验收报告交给 [hardware-design-review](../hardware-design-review/SKILL.md)，先用[台架可执行性检查](../hardware-design-review/references/bring-up-troubleshooting.md#测试大纲与台架可执行性)锁定现场设备、接线分支及原始测试项目。工程阻容选型按 [component-sourcing](../component-sourcing/references/sourcing-queries.md#定稿前回查标准阻容库)核本地候选及定稿身份。

## 专项调用与操作权限

遇到“建库后变白”，先定位用户打开的库、板上位号或整板导出件及其版次。器件选型提供原始模型，建库核嵌入和覆盖色，最终显示回到指定查看入口。工位接线图先冻结端点和实物分接，再按项目视向、线号与线径出图；批改后用 `hardware_tool.py wiring-label-check` 核保存版导出的字段与标注外框，复核端点和实际图面。见[专项交接](references/route-matrix.md#工位接线与外观问题回流)。

有实际复用需求且已有获准模块来源时，在同一次 `start` 加一个可区分的 `--module-query`，可配 `--module-root`。无获准可用项目库且无需复用时省略检索。空目录或零命中后按现有工件推进。 [模块包检索与核对](../hardware-project-library/references/module-packs.md)

生成或修改原理图、PCB、网表和制造包后，按[保存态回读](references/saved-design-readback.md)核实际连接、原生报告和工件身份，再报告已验证范围。

写入中文或 Unicode 元件字段时走[中文与 Unicode 验收](references/saved-design-readback.md#中文与-unicode-验收)。有色模型的几何、嵌入颜色和目标工件显示分别核对，见 [STEP 与装配核验](../altium-library/references/series-and-mating.md)。

1. 确定动作、源工件或设备、平台与版本、已保存或现场状态、所需证据、已授权范围和停止点。关注实际意图。原理问答、工具介绍、引用旧提示词等按所请求的资料任务处理。
2. 同名专项优先采用用户精确点名的来源，其次沿用项目或当前流程已选来源，其余采用当前有效的随包来源。固定批处理调用随包脚本。用户或项目已选其他来源时，按该来源自己的入口执行。遇到入口冲突、平台差异或跨阶段交接时读 [路由矩阵](references/route-matrix.md)。核对必要的可用性与实际签名，同一阶段就同一职责只选一个入口。
3. 在现场接入、写入、构建、控制设备和外发前，用 [权限门禁](references/permission-gates.md) 按实际动作及参数定级。L0 离线只读，L1 现场或在线只读，L2 隔离副本写入与有界本地动作，L3 原工程写入、模态 DRC、Computer Use、硬件控制及外发。若只授权了较低风险动作，先交付可独立完成的工作，再请求本次升级许可。
4. 按当前约定让专项执行并读回结果。跨阶段交接沿用证据和工程版次。发现源头问题时暂停受影响的下游操作，标记依赖结论失效并回流重审。实际通过、仍缺的证据和待许可动作分别记录。

按交付深度从能完成请求的最短入口开始。单项事实用定向工具，已有工件的重复处理用脚本，工程决策或冻结才进入相应核验。已有证据足够就交付，缺一项补一项。采购、建库、报价和出文件按当前目标分别触发。

专项交付后把证据带回用户所求的完整结果。条件变化时重核依赖它的决策，复用其余有效证据。

新建或重绘电路符号与原理图按[原理图风格与验收](references/schematic-style.md)选用户或项目基准。整机接线图按[接线与线束流程](references/wiring-diagrams.md)选端点表达、样式和验证入口。只核连接、查参数或局部改值时沿用现有表达。

画图时按产物选入口。说明或教程用的电路图走 [Schemdraw](../draw-schemdraw-circuit/SKILL.md)，未指定时交 SVG 和源码，按需提供 PNG 预览。要求可在 EDA 中编辑的原理图时走 [电路设计](../design-and-review-circuit/SKILL.md) 与目标平台。要求运行和波形时选经过核对的仿真入口。

## 工程资料检索

已挂载本机资料时，工作态先看 `knowledge_screen.task_sources` 的对象、页码和核对动作，再看通用风险。遇到同名异厂、后缀不同、版本冲突或图纸，先核原件。扩展架命中只作线索。未取得对应证据不能宣称已经验证。单点任务按原短路径处理。

需要用手边的数据手册、应用笔记、标准或教材支持结论时，按 [工程资料检索](references/engineering-knowledge.md) 定位版本、查正文并回读原页。已有逐页 OCR 数据时，直接用 [本地 OCR 检索](references/ocr-books.md)。引用时保留版次、物理页和已确认的印刷页。通过外部服务检索私有资料时，按[权限门禁](references/permission-gates.md)先核对发送范围。

`design_flow.py basis --theme 专题 --role design` 可批读对应原页，并可合并 `--rule`。图表会改变工程判断时，用 `knowledge.py render-page` 或打开原件指定页核接法、波形坐标与图注。资料导入和索引构建按维护任务调用，设计过程直接读已有证据。

超出低风险参数微调的设计或审查，按 [设计与审查规则](references/design-review-basis.md) 查与当前工况相关的规则，并把适用条件、来源及闭环证据交给对应专项。

当任务需要定量核对 SAR ADC 建立误差或 PDN 目标阻抗时，使用 [工程预算](references/engineering-budgets.md) 的离线计算。将模型结果和实际工程证据分别交给下游。

涉及 SI、EMC、热与降额、绝缘、DFM／DFT 或器件资格时，按 [工程核验与交接](references/engineering-verification.md) 选读对应主题。已有明确输入时用同页的离线命令，工程结论随适用条件、项目限值和证据交接。

## 工作深度与结果交接

**汇报与工件严格同源。** BOM、原理图、仿真、实测、审查和构建回执均以最终读回的工件或实际回执为准。摘要按有关对象及字段报清覆盖数和分母，点明待核实、缺货、估算、行为级模型和未实测的范围。无法统计时写清未知原因及缺口。只对有对应证据的范围使用“已核对”或“已闭环”。 [汇报与工件的一致性](references/design-workflow.md#汇报与工件严格同源)

正式记录字段、后端状态与调用示例见[证据外壳与后端诊断](references/evidence-and-backends.md)。

单点问答、单项查料及模型计算直接给条件、结果、适用范围和缺项。专项审查、仿真验收、制造冻结或阶段门禁使用版本化 `evidence_envelope`。在三个已接入的批处理 `kicad-report-check`、`release-check`、`bench-check` 上加 `--formal`。原始工件与专项状态随记录保留。KiCad 的 `no_reported_findings` 只描述该报告的可见项目。保守包络触碰界限时，查能否实际达到或由独立证据证明越界。

按 [11 域工程索引](references/lifecycle-domain-index.md) 选取本次主题，按 [来源版次与页码](references/source-index.md) 核查采用的原文。确定性计算见 [计算输入和退出码](references/model-checks.md)。运行条件缺失时，用 [backend_doctor.py](scripts/backend_doctor.py) 离线核配置、安装与已有观察证据。

保存态解析先选一个解析器和一个目标文件。现场经授权后，先读目标工程、文档身份与活动窗口，限用对应对象族。空列表、焦点不符、缺编译或不支持时记录覆盖缺项。Multisim 先选既有网表/结果或经批准的副本，核模型与测点后才选择所需分析。写后超时记 `outcome_unknown`，先独立读回目标和差异。可信批准来自用户或宿主授权记录，模型填写的 `approved=true` 无效。

## 可直接运行的批处理

任务已明确匹配下表、采用本机入口且输入与权限已明确时，直接调用 [hardware_tool.py](scripts/hardware_tool.py)。用 `list --json` 取固定目录，`<命令> --help` 取参数，必要时以 `--plan <命令> …` 预览本次读写。流程步骤、缺项和停止结果由专项脚本返回。

| 任务 | 子命令 |
| --- | --- |
| 盘点保存的 AD 工程成员、多个图纸、板卡或定位位号 | `ad-saved` |
| 核接线图实际端点与原生标注导出 | `ad-saved` 读 WirDoc，`wiring-label-check` 读字框 |
| 已存 SchLib 与 PcbLib 配对、单脚多焊盘 | `library-link-check`。显式映射从独立针表取证 |
| 整板白模初筛／指定器件溯源 | `board-step-check --inventory --all-placed --summary`／单个位号加 `--source-step` |
| 按清单核主表、附表和双表一致性 | `bom-batch-check` |
| 汇总已有 KiCad ERC/DRC JSON 的严重度、排除项和覆盖 | `kicad-report-check` |
| 从保存的 KiCad 文件生成新的 ERC/DRC 证据 | `kicad-native-check` |
| 按已核对的网表和量测合同执行后台仿真 | `spice-run` |
| 物料档案预检、批量映射或按已核对证据补 C 号并出 CSV | `bom-archive` |
| 将现成的选型 JSON 转为底稿、HTML 或按需 Excel | `selection-export` |
| 核对同一装配变体的 BOM、CPL 和不贴装位号 | `assembly-check` |
| 核对采购资格表或冻结制造包 | `sourcing-lock-check` / `release-check` |
| 按给定限值核对既有台架测量 CSV | `bench-check` |

固定批处理只包含离线读取和已指定工件的本地输出。固件、仿真和其他已有入口见 [批处理用法](references/local-tools.md)。现场、前台、设备操作与外发继续按权限门禁处理。

## 器件任务的交付停点

- **同一批的主表和附表**先按用户要求列出独立清单。单份物料档案直接交专项；明确成对交付时用 `bom-archive --profile archive-pair`，整批从最终目录运行 `bom-batch-check`。预检需读 `export_ready`。涉及紧固件、定位件时核实际机械配合。 [档案核对](../bom-material-archive/references/bom-archive-tool.md)
- **板上模型变白**用 `board-step-check --inventory` 读当前 PCB 的实际引用、着色和覆盖色；交整板外观时再以同版查看证据核验。**工位图**按端点和图面两条证据检查，发裁线前核空端处置。**功率级失效**从实际器件两端及同步对照量判因，布局只支持相应假设。 [离线命令](references/local-tools.md) · [失效定位](../hardware-design-review/references/bring-up-troubleshooting.md#功率级重复失效)

- 找器件、核对已知型号或筛选阻容规格时，优先复用可用证据。用户提供标准阻容索引时走 [本地查询与回退](../component-sourcing/references/sourcing-queries.md#标准库优先与外部检索)。补证、现货和数量价用当前实际可用的定向渠道工具，默认在正文交付。只做物料档案转换或补齐渠道料号时，由 `bom-material-archive` 交付所需 CSV。原理图、网表、PCB 和器件库按实际需要进入。
- 已有一份精确 C 号或完整 MPN 清单需要查技术详情时，直接运行器件专项的 [批量精确查询](../component-sourcing/references/batch-lookup.md)，沿用仍适用的报告只补缺项。多位号按同一组硬条件选型时，先用 [选型条件分组](../component-sourcing/references/selection-depth.md#批量同条件分组)。
- 用户要求为工程选用或替换器件时，即使只有一个位号，也由 `component-sourcing` 整理已核验的选型数据并按 [导出流程](../component-sourcing/references/ad-selection-export.md) 生成默认的 HTML。用户明确指定的文件格式和范围优先，Excel 按需从同一份数据导出。工程字段及商品页证据以 [AD 字段规则](../component-sourcing/references/ad-field-rules.md) 为准。

## Altium 与日常查询

- 按图纸建库、改库、扩展系列或检查插合模型时走 [altium-library](../altium-library/SKILL.md)。准确立创 C 号的 3D 先独立下载 STEP。发布前从保存库核脚号、焊盘与孔、模型落脚、PCB 座面、外形和方向，按[封装放行核对](../altium-library/references/footprint-release-check.md)记录。共享库合并走[候选库放行](../altium-library/references/library-update-guard.md)。线对板库按胶壳满配端子，项目用途及接线写同版逐针表。
- 审查或读取 Altium 保存文件时，先用离线库或保存工程解析。离线缺少必要证据，自动转现场前须单独请示。已获桥接许可且现场仍无法解决时，再单独请示 Computer Use。桥接读取不扩大到模态 DRC、写入或桌面操作。
- 用户明确要求“查看当前已打开的 AD 工程/板卡”时，已授权该现场的 L1 只读桥接。日常选型或查料请求直接覆盖 `components` 的 L1 只读查价。在这两类只读任务中，新增 L2 写入或 L3 动作须另外确认。
- 离线库遇到 `allowed_paths` 拒绝时，先问用户指定允许的目录或副本路径。保留原工程和现有权限边界。
- `ltspice-mcp` 优先后台网表仿真。SOLIDWORKS 优先用本机 SDK 和模型，`swapi-pilot` 只用于公开 API 标识查询。3D 文件、几何数据及工程资料默认在本机处理，外发须事先获批。若需运行本地 COM 脚本，先检查实际代码及参数。任何可能抢焦点、弹交互对话框或发送键鼠输入的动作，都要按 [前台和外发许可](references/permission-gates.md#spice-与-solidworks-前台和外发许可) 在执行前取得用户针对本次动作的批准。

本技能的门禁通过代理在调用前检查、申请及等待来执行。具体接口的技术限制和审批契约仍按实际工具处理。复核技能行为时使用 [验收用例](references/acceptance-cases.md)，把模拟轨迹与现场执行证据分开。
