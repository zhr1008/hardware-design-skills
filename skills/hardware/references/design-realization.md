# 从需求到可复验的实验电路

AD 正向交付、多层布线、双运放级联、差分通道和知识作用核验优先看 [Altium 项目与多层板](altium-multilayer.md)。同一条命令可生成独立 AD 工程及选定的交叉验证，现场编译、原生 DRC 与三维视口另验。

当用户要求从用途和工况出发设计电路，用这一流程把需求、选料、物理连接、封装、仿真与反例放在一起核验。保持用户规定的输出平台和权限。这里只生成新的本地实验目录，不调用运行中的 EDA 或设备。单项查料、算式、确定接线成图和报告转换直接进专项。

## 先判断设计自由度

1. 把需求翻译成端口与接收引脚。写明正常、复位、掉电及单点失效时谁驱动、允许范围、采样或过渡窗口、参考地和实际负载。把硬限制与暂估值分开，特别标出输入电流方向、反相逻辑、初始公差和热态有效值。普通非致命缺项可用有界假设推进。安全、反灌、最大额定、不可逆故障或制造硬冲突未闭合时不放行。
2. 从已有的 `start design --work --compact`、原始资料和获准的项目模块取证。同一目标可把已保存工作单传给 `--knowledge`。没有工作单时，`realize` 自动调取规则、原页和原厂依据，记录实际命中与缺件。先核书中方法的适用前提，订购号特有限值用对应原厂版本，不将类似器件的模型或资格移植过来。
3. 需要定拓扑时先保留一个最简单且可证伪的对照。用功能约束驱动参数或结构搜索。没有匹配功能时，主动从资料、物理原理和模块提出两个实质不同的连接方案，为每个方案生成独立输入，复用同一负载和验收指标。不能因没有现成示例而退回口头建议。用户已经指定连接时，优先尊重原网表，联动参数只在指定的候选集合里变化。
4. 先排除物理硬冲突和量测失败，再按合格供货、未解边界、器件数与裕量选工作样件。根据反例最早能推翻的假设，依次修改参数、器件、级间驱动或系统接口。零通过说明当前搜索预算未找到可用候选。扩大搜索须保留原始指标和失败原因。
5. 独立检查实际图纸、库和生效网络。接收端电平、时序、热、回流、装配与可调试性分别验证。正式交接继续走 [系统契约](system-contract.md)、`assess`、`impact` 与项目签核。任何方案选择均不授予 L1–L3 操作权限。

## 从已有例子开始，交付时替换为本次需求

从本技能目录运行。所有值使用 SI 数值，文件使用 UTF-8。输出目录必须不存在。省略原生工具只生成可编辑资料和待验网表。没有供应快照或指定工具时可继续比较，退出码通常为 2。

```powershell
python -B -X utf8 scripts/design_flow.py realize assets/design-briefs/chain.json --output-dir work-01 --view
python -B -X utf8 scripts/design_flow.py realize assets/design-briefs/mask.json --output-dir work-02 --max-trials 4 --board --view --ngspice-cli <本机ngspice> --kicad-cli <本机kicad-cli>
python -B -X utf8 scripts/design_flow.py realize brief.json --catalog parts.json --assets vendor-assets --models reviewed-models --output-dir work-03 --board --view --ngspice-cli <本机ngspice> --kicad-cli <本机kicad-cli>
```

| 调用方式 | 输入示例 | 如何判断是否够用 |
|---|---|---|
| 多级设计 | [分压与滤波](../assets/design-briefs/chain.json) | 单级模型可快速淘汰不合理值。级间加载时将各块的 `tests` 设为 `external`，必须另给全链试验，避免把输出重新接理想源 |
| 未指定接法 | [频率目标](../assets/design-briefs/mask.json) | 给离散频点上下限、源阻、负载、元件级数与候选值。以串联开头，交替串联和对地并联，枚举 R/L/C，ABCD 复算各端点，再从实际接线独立列节点方程核 ngspice |
| 自定义网络 | [指定物理引脚并联动改值](../assets/design-briefs/pins.json) | 同一 `search.refs` 使用同一个数值，组间可独立调整。适用于桥路、陷波等未列入功能表的接法。指定极性与反馈路径，不能猜接地或漏脚 |

`hardware-brief-v1` 最少给 `schema / id / revision / variant / intent`，再给功能块或明确器件。板外接口用 `ports` 列实际脚号，数组从 1 开始，非顺序脚用字符串映射，NC 为 null。网络名用英文短标识，GND 是仿真参考。示例始终标为 `input_kind=example`。真实设计输入改为 `provided` 并保留 `assumptions`、`evidence` 及量测判据。自由文字不能替代数值测试。

| 功能标识 | 必须做的选择与主要边界 |
|---|---|
| `response_mask` | 1–5 个元件、1–8 个频点。离散约束不能覆盖连续频段、真实寄生或内部极值。另扫频带和高 Q 峰 |
| `pwm_voltage` | 比较单级 RC、两级无源和双缓冲。给驱动器时明确两个单元的正负输入、输出与共用电源。按实际占空、负载、偏置、源阻与输出电流核纹波和建立 |
| `current_voltage` | 单只与两只并联分流对照，复核接收负载、额定功耗、顺从电压、过量程及采样回路。并联另核温升、走线和均流 |
| `logic_driver / biased_input` | 逐方向区分推挽、开集电极和外部上拉。分开核复位漏电、门限、灌拉能力和寄生电容。时域简化模型不证明掉电高阻或迟滞 |
| `attenuate / gain / lowpass / indicator` | 带负载的分压、同相增益、一阶低通和限流。真实电源、极性、压摆率、容性负载、最坏电流与温升回各自专项 |

在 `devices` 声明有源器件的 `mpn/package/names/source/models`。每个模型用物理针号 `order`，不能用符号绘制顺序替代。支持电阻电容电感，二极管、双极管、MOS 的受限参数模型，反相器、缓冲器、运放近似或外部 `.subckt`。厂商模型必须绑定文件名、SHA-256、完整型号、证据和子电路，建议列出原始 `ports` 供交叉复核。兼容 PSpice 时显式选择 `dialect=ps`。只运行已审核的纯文本模型，不接受任意脚本、控制命令、继续引用文件或用户给出的可执行表达式。

对于有源替代，在功能块 `alternatives` 逐个给 `driver / pinmap / limits / open`。另核完整型号、资料与物理封装。反相级的 `limits` 重给 `vol_max / voh_min / sink_a / delay_s / vt_fall_min / vt_rise_max / reset_leak_a`，包含控制端和器件合计漏电。典型值或测试工况不匹配列入 `open`。备选通过某一典型点不解除这些缺口。

## 选料和建库

- `--catalog` 是已有 `component-sourcing` 取得的候选数组，每项有国内准确 C 号的 `part` 和独立 `stock_receipt`。复用 `compare_supply` 的品牌、制造商、资格、渠道和时间依据。全板累计每个 C 号，区分零售池、库存总数、MOQ、步长和最终报价。先查获准标准库，合适国产优先，阻容优先风华，缺货反推器件组合。单个商品页的库存不能替代可下单数量。
- `--assets` 只读取同目录下按准确 C 号分组的 `easyeda_raw.json`。交叉比较脚号、IC 脚名、孔径、焊盘和旋转。供应封装仅作参考，原厂焊盘图优先。自定 `packages` 含 `source`、适用 `mpn` 和按脚号的 `pads`。坐标以封装中心为原点，X 向右、Y 向下，单位 mm。长槽、旋转异形或一脚多焊盘转专项。无原厂或供应依据的简易焊盘标为预估。
- 项目输出 `Local.kicad_sym`、`Local.pretty` 和相对库表。真实供应快照齐全时输出候选 AD 字段表。未知配套、特殊件和不完整参数转专项。板端座的配套件和满配量按既有规范处理。
- 需要 AD 时，在含 altium-monkey、olefile、OCP 的环境运行 `python -B -X utf8 scripts/design_flow.py project-library work-03 --expect <原交付清单摘要> --assets vendor-assets --output-dir ad-candidate`。逐料核准确供应模型、颜色、实体覆盖、保存变换、符号表头、独立中文参数及同号焊盘。只生成独立候选。用 `library-link-check` 核内嵌和独立 STEP，再按原厂引脚 1 和实际装配核姿态。缺模型、颜色或资产身份不确定时保留缺口，不擅自造白模。不支持自动替换共享库。

## 保存、独立回读与失效

- `--board` 支持低压 2、4、6 层试验板，按 [多层布线边界](altium-multilayer.md)核对完整图元。板框和位置用 mm，`anchors` 固定器件中心、`keepouts` 指定禁布矩形、`near` 限定真实脚对距离。未证明阻抗、载流、隔离、热、SI/PI、生产 DFM 或机械装配。
- `--view` 生成 `design.html`。切换入选和失败方案查看实值、裕量、库存和工况，查看原生导出图以及顶底层。编辑器只导出下一份输入。重新运行才会产生新结论。图纸可读性和实际逻辑连接分开验收。
- 按首次返回的独立 `manifest_sha256`，调用 `realize brief.json --recheck work-03 --expect <摘要> --output-dir rechecked --kicad-cli <程序> --ngspice-cli <程序> --models reviewed-models`。重建意图、另取副本重跑，不执行包内命令，不按已有报告自证通过。修改后应另起版本。复验不刷新供应时间。
- 按 `observation-template.json` 的测点子集组织 `design-observations-v1`。填 `kind`、板号、固件摘要、来源、原始 CSV 相对文件名和 SHA-256，以及每项同单位绝对不确定度。CSV 列为 `test_id,value,unit,board_id,hardware_revision,firmware_sha256`，禁止以虚构板号或固件冒充现场证据。模拟夹具明确选择 `simulation` 或 `synthetic`。可用 `refine` 增加实际负载、源阻或寄生，CSV 行名 `condition.<块名>.<参数名>`。仅允许收严工况。
- 带 `--previous work-03 --expect <摘要> --observations observation.json` 重新执行。真实越界淘汰同一实物组合，保护带跨界维持待测，未测点仍开放。更改输入、接线、版次或判据必须重新绑定。不可用批准字段绕开操作授权。
- 退出码 0 表示声明范围的候选、回读或独立试验库动作已核。1 表示本次选择被否决或旧包冲突。2 表示证据不足、缺后端、输入不完整或无法核验。所有状态都不自动签核或发布。KiCad 缺逐规则覆盖时，保留 `coverage_incomplete` 和实际报告数量，不能宣称零报告即整板通过。
