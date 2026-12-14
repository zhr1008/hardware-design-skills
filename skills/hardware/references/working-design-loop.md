# 工作态设计闭环

## 从现场问题到最小决策

1. 确认要改变的决定、测点、使用模式及不可动项。既定接线绘图、单料查询、已知公式与低风险参数微调直接交专项。开放任务只启动一次工作态。跨阶段签核仍按[工程流程](design-workflow.md)。
2. 核 `route` 和 `next_study` 的适用前提。按 `reading` 回原理、图和边界，再看 `projects` 的工况与差异。例如看到 ADC 应先区分连续前滤波与切换后共用慢滤波。电感饱和曲线、封装引脚与工厂能力必须取实际型号和工艺。
3. 给出最低成本路线、备选和能区分两者的测量。`windows` 反算单个可调量的连续范围，开区间不含端点。多项 `metrics` 各自用原量纲判定。先看硬冲突和 `unresolved`，再比较余量、供应和可调试性。不能把多项裕量求和抵消风险。
4. 保持关键输入不变，先做一个足以推翻假设的独立实验。模型边界成立但目标失败时改参数。区间没有交集时回退架构。测点或模型不适用时先换测法或模型，避免用调整数值掩盖错误。
5. 对上游改动只重算有依赖的指标，正式工程按 `impact` 传播受影响对象和变体。工作态不签核，不给操作权限。没有原生工程、实板、生产证据时逐项保留缺口。

## 模型选择与复测

[跨阻、迟滞和二阶低通的完整实验入口](knowledge-in-design.md)使用 `experiment`。采用 `lesson-candidate` 提炼经前后复核的候选。不得让相同模型和数值求解器的吻合覆盖实际越界。

| 联算 | 必须先核 | 反算可以改变的决定 | 证伪方法与停止条件 |
|---|---|---|---|
| `tia-stage` | 单向电流、偏置余量、输入及反馈寄生分开 | 联算 Rf 和 Cf 可行区间，选择前端增益或分级 | 扫结电容、相位裕量与过载恢复。反馈极点不能代表完整带宽 |
| `hysteresis` | 反相端接被测量，区分开漏和推挽 | 从双门限反算 R1 和 R4，复算电阻角点 | 比较慢升、慢降和上下电。负载显著分流时重建模型 |
| `sk-lowpass` | 单位增益、等标称电阻，低阻源与反馈电容支路 | 从巴特沃斯目标反算两只电容，核 Q 与 −3 dB 点 | 对比源阻上界与低阻驱动，包络超界需查能否同时达到 |
| `adc-chain` | 每路前滤波持续运行。独立最坏通道阶跃。每路速率、总转换能力、转换死区和建立预算分开 | 理想缓冲 RC 与两种单位增益二阶滤波比较。速率下界取基带奈奎斯特条件，上界取采集时间。验算内部顶点及指定频点，不能当完整抗混叠结论 | 交替满幅与固定同一输入，对比采集时间、运放宏模型、基准扰动。切换后共用前滤波、ΔΣ 或带通采样不能套此模型 |
| `bus-corners` | 同一电源、集中 RC，各线分别取最弱灌电流和电容上界，额外支路含全温偏差 | 最强并联角限制最小阻值，最弱角限制最大阻值，扣除探头后反推布线电容。区间空则先减容、改变上拉架构或速率 | 消除重复上拉后对照最远引脚上升时间及 VOL。高电平漏电、转换芯片及跨电压域需独立模型 |
| `spi-link` | 每周期发射一次、对侧边沿采样。区分往返最迟到达与下一位最早改变 | 时序给频率上界，吞吐给下界。对照原时钟、二分频、四分频。无交集时改帧间隔、采样方式或返回时钟 | 分别核首位、片选、换向、占空比与极端温区。外设标称速率不能代替链路延迟 |
| `rail-thermal` | 正向 LDO 在负载、温度下的最大压差、地脚电流及相同装配热路 | 低输入算端口压差，高输入算损耗与可接受热阻。改善散热无法补偿低输入失稳 | 在两个极端分开测输入脚电压和有依据的结温代理。启动和短脉冲不复用稳态结论 |
| `buck-stage` | 单相连续降压、实际频率上下界、热态电感、偏置后电容、保护下限 | 用峰流、连续导通、纹波和铜损反求电感下界，用最短导通及关断限制频率上界 | 核饱和电流定义，独立检查稳定度、瞬态和限流。进入断续、跳脉冲等模式须更换模型 |
| `pad-stack` | 同一基准的间隙极差、压力允许范围和受压有效面积 | 压缩上下界反推标称厚度。无交集则调整壳体或公差。接触失效时热模型待证 | 压痕、压力和板弯与界面温差同测。体材料热阻不等于整条热路 |
| `harness` | 单程长度、往返截面、接触界面总数、热态电阻率、同时通流数 | 用老化接触电阻扣除接点压降后反求线长。线材、满配端子和单接点损耗独立限值 | 额定负载下分段四线测压降及热稳态。工位接线图和满配库件不替代实际裁线及降额证据 |
| `rf-link` | 远场视距、对应速率灵敏度、实现增益和馈线损耗，避免重复扣失配 | 接收端预算反推 EIRP 下限，与项目限值取交集。改天线、布置或接收方式前先核限制 | 测装壳前后与方向最差点。遮挡、多径、近场或法规结论另验 |

联算字段、示例、边界及一手依据由 [模型定义](../assets/linked-studies.json) 统一维护。先核 [专题表](../assets/engineering-playbook.json) 的物理页与 `action`。多路采样对照 TIPD173 的实际接口，开漏看 TI SLVA689A，隔离 SPI 看 TI TIDUED8 第 5、7 页与具体从机的时序表，电源看 SLVA477C、SLVA422A，线束对照端子试验说明及 TIDUD92。主站 URL、原书版次和页码须对同一个文件摘要。原厂参考板不能替代项目板。

## 复用数值与反证

在技能根目录使用 UTF-8。以下是可复算的设计假设，不能写成实测。正式交接保留版次和变体，跨基线不继承旧工作单。

```powershell
python -B -X utf8 scripts/design_flow.py start design --compact --work --study bus-corners --value vdd=3.8 --value vol=0.4 --value sink=3 --value rise=300 --value cap=210 --value probe=19 --value ohm=1150 --value tol=1 --value ppm=100 --value delta=60 --value parallel=0 --value external_tol=0 --value leak=0 --save-work base.json
python -B -X utf8 scripts/design_flow.py start design --compact --work --previous-work base.json --value ohm=1200 --save-work choice.json
python -B -X utf8 scripts/design_flow.py start eco --compact --work --previous-work choice.json --value cap=450
```

- 使用能保留 UTF-8 的终端。前两步由低电平电流超限转为两个约束均满足。最后一步只影响上升沿的数值依赖。`unchanged_numeric_checks` 不代表允许沿用原签核或原始回执。程序重算原工作单，核输入、公式、筛选结果、基线和摘要，不从旧包执行脚本。
- 需要回代具体货号时，使用同一工况的 `--supply` 证据。当前仅 `bus-corners` 支持自动逐颗回代阻值、偏差和温漂。其他工况必须由专项建立应用对应。只见商品页、身份矛盾、库存不足或销售步长缺失时不能下采购结论。`eligible` 只代表当前比较条件同时满足，仍不代表批准。不同渠道不相加。
- 多指标证据按[回读格式](engineering-work.md#定量反证与回读)，再在回执和归一化原始记录中同时增加 `metric`。例如 `choice="1200 Ω"`、`metric="rise"`、`unit="ns"`。用完整本次输入及 `--observed` 复核。不得拿所有错误项的数量作为测量值。独立回读若与计算相反，先核取样点和物理前提。

## 从工作单到可编辑功能图

经授权在独立新目录生成副本。仅支持上述 `adc-chain` 与 `bus-corners`。有多个满足条件的候选时用 `--choice` 加候选原名。使用已安装后端的实际绝对路径，命令示意如下。

```powershell
python -B -X utf8 scripts/design_flow.py prototype choice.json --output-dir study-01 --draw --kicad-cli $KiCadCli --ngspice-cli $NgspiceCli
python -B -X utf8 scripts/design_flow.py prototype choice.json --output-dir audit-02 --recheck study-01 --kicad-cli $KiCadCli
```

| 负责人 | 输出及核对点 |
|---|---|
| 电路专项 | `study.kicad_sch`、配套符号库、工程、连接表、数值表以及仿真实验。抽象缓冲器、外部逻辑端口和等效总电容不直接转成采购 BOM |
| 绘图专项 | `--draw` 生成可维护 Python、SVG 与 PNG。复核引脚端点、相交是否连接和方向 |
| PCB 与仿真专项 | 用显式后端从原生文件导出 XML、PDF 和 ERC，逐脚核引脚、网络、值与器件。ngspice 比对滤波频点、公差顶点及建立或总线高低角。缺后端时仅保留已生成的工件 |
| 硬件入口 | 读 `prototype.json`，分别看 `connectivity_matches`、`simulation_agrees`、`issues`。重验只使用指定工作单与原生文件，另生成可信伴随文件，模拟结果需另跑。退出码 0 仅表示限定模型与图核对通过，1 为冲突，2 为覆盖不全、缺项或使用错误 |

原生工具报零条违规，但未声明检查范围时保留 `coverage_incomplete`。功能样图不含完整供电、保护、真实器件物理引脚和 PCB，禁止直接下单。工作台仅浏览、计算、检索本机资料和导出本次数据。写工程、设备操作、前台或任何外发仍按[权限边界](permission-gates.md)。

## 增量导入与回读

不修改原件。将 OCR 的结果按原件 SHA-256 分目录，每份使用一个或多个 `*.jsonl.gz`，每行包含 `source_sha256`、正整数 `page`、`method`、`lang` 和 `text`。只处理没有正文的物理页，保留空白图页。工具不启动外部 OCR 服务。

```powershell
python -B -X utf8 scripts/reference_ocr.py plan
python -B -X utf8 scripts/reference_ocr.py merge --chunks 识别结果 --output 新索引.sqlite
```

新索引须在完整副本内核原件、FTS 和页码。不得直接替换运行库。索引里 OCR 只用于定位，图示、单位、公式和版本回读实际 PDF。已有登记的图页不重复派发。无重分发许可的正文和原件只留本机。
