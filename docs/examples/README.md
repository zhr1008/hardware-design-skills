# 用公开样例复现一次设计决定

[主页](../../README.md) · [工作流程](../workflows/README.md) · [验证方法](../validation/README.md)

所有示例都是合成输入。从主分支仓库根目录运行，不接板卡、不写原工程。前四例只读。第五例起会在对应的新目录生成实验文件。输出目录已存在时换一个名字，便于对照前后版本。

| 想先看什么 | 示例 | 环境 |
| --- | --- | --- |
| 选值能否满足一个指标 | [上拉窗口](#计算上拉电阻窗口) | Python |
| 只有少量观测数据 | [平方趋势](#从三条数据排除不合适的解释) | Python |
| 没给内部接线 | [标定与真值表](#从端口推导接法) | Python |
| 能不能直接用已有模块 | [检索模块](#找到模块后还要查什么) | Python |
| 给出电路和原生检查 | [三频点滤波](#从三个频点选出一个电路) | Python，可加 ngspice 与 KiCad CLI |
| 多个接收器共用输入 | [多端口联合综合](#检查同时加载) | Python，完成仿真还需适用模型和工具 |

## 计算上拉电阻窗口

采用开漏总线和集中 RC 的示例模型。这里的电压、时间和电容是题设，不是任意总线都能沿用的限制。仅当声明的角点确实可能同时出现时使用 `--reachable`。

```powershell
python -X utf8 skills/hardware/scripts/engineering_checks.py evaluate --check i2c-pullup --assume-model open_drain_lumped_rc --bounded --reachable --input vdd_max_v=3.6 --input vol_max_v=0.4 --input iol_min_a=0.003 --input rise_max_s=0.000001 --input bus_cap_max_f=2e-10 --input r_ohm=2000 --input tolerance=0.01
```

- 低电平电流给出下限，`(3.6 − 0.4) / 0.003 ≈ 1066.67 Ω`。
- 30% 到 70% 的单极 RC 上升过程给出上限，`1 µs / (0.8473 × 200 pF) ≈ 5901.10 Ω`。
- 2 kΩ ±1% 实装范围为 1980–2020 Ω，处于窗口内。把 `r_ohm=2000` 改成 `r_ohm=6800`，6732–6868 Ω 全部超出上限，应返回 `fail` 和退出码 1。两者的 `physical_validation` 均为 `false`。

实板应另核并联上拉、探头负载、漏电与最差温区，尤其是连接器另一端已有上拉的情况。[模型适用条件](../../skills/hardware/references/model-checks.md)

## 从三条数据排除不合适的解释

[heat-probe.json](heat-probe.json)把环境、风量和测量方法保持一致，只改变电流。在 0.25、0.5、1 A 下，模拟的稳态温差为 2.3125、3.25、7 K，误差界 ±0.03 K。

```powershell
python -X utf8 skills/hardware/scripts/design_flow.py probe-law docs/examples/heat-probe.json
```

`compatible` 中有 `square`，状态为 `compatible_only`。前两点能定出 `ΔT = 2 + 5I²`，第三点与它相容。相似曲线可以来自不同的热路径。下一步应保持电流，改变散热条件或加独立温度测点。这个命令只处理文件，不对设备发指令。

## 从端口推导接法

```powershell
python -X utf8 skills/hardware/scripts/design_flow.py infer skills/hardware/assets/port-targets/matrix.json
python -X utf8 skills/hardware/scripts/design_flow.py infer skills/hardware/assets/port-targets/logic.json
```

[模拟例](../../skills/hardware/assets/port-targets/matrix.json)里，`AVG` 对 A、B、C、D 的系数均为 0.25。对比差动分量的正负号，检查接收端极性。切换到[逻辑例](../../skills/hardware/assets/port-targets/logic.json)后，程序找到一个共用中间项的四个二输入与非门候选。仍需核实际输入阈值、输出驱动和传播时延。

`infer` 不会生成原理图。需要把已确认的输入交给 `realize` 时，用 `--save-brief` 写新文件。标定点不能独立约束未知系数时，应补独立激励。[端口模型和限制](../../skills/hardware/references/port-synthesis.md)

## 找到模块后还要查什么

```powershell
python -X utf8 skills/hardware-project-library/scripts/project_library.py module-search --library skills/hardware-project-library/assets/module-packs --query adc-front-end
```

应命中 `sar-adc-input`，样板修订为 `0.1.0`。检查 `matches[0].fit`。限定范围内，`integrity_ok` 为真只说明模块文件完整。未提供目标工况时状态为 `needs_input`，实板证据仍为 `pending`。拿到真实信号摆幅、源阻、负载和采样时间后，再做 [module-fit](../../skills/hardware-project-library/references/module-packs.md)。

## 从三个频点选出一个电路

[mask.json](../../skills/hardware/assets/design-briefs/mask.json)给定 50 Ω 信号源和 100 kΩ 负载。要求 2 kHz 至少 −3 dB，100 Hz 与 50 kHz 各不高于 −12 dB。允许最多三个器件，电阻 ±2%，电容 ±15%。

### 第一次运行，只用 Python

```powershell
python -X utf8 skills/hardware/scripts/design_flow.py realize skills/hardware/assets/design-briefs/mask.json --output-dir mask-draft --view
```

先看 `mask-draft/decision.json` 的 `native_status`、`verified_metrics` 和 `todo`。本例未指定原生工具，预期可看到工程草案、`not_executed` 和 0 个已验证量测，退出码 2。不要根据草案中的元件值直接订料。

### 第二次运行，交给真实工具

以下是 PowerShell 示例。先安装并检查两个 CLI，确保使用受信的本地程序。未装相应后端时保留上一步的结果即可。

```powershell
$sim = (Get-Command ngspice -CommandType Application).Source
$eda = (Get-Command kicad-cli -CommandType Application).Source
python -X utf8 skills/hardware/scripts/design_flow.py realize skills/hardware/assets/design-briefs/mask.json --output-dir mask-checked --max-trials 4 --board --view --ngspice-cli $sim --kicad-cli $eda
```

Windows 发行包的 ngspice 控制台程序也可能叫 `ngspice_con.exe`。工具不在 PATH 时，直接把变量设为核实后的绝对路径。

**一次可复算的结果。** 用 KiCad CLI 9.0.7 和 ngspice 46 对上面的公开输入做本地试验。第一种 RC 接法在 100 Hz 只有约 −1.20 dB，不能满足低频抑制。入选方案如下，节点名和元件值可以在 `engineering-bom.csv` 与工程原理图中交叉确认。

![三频点滤波候选的完整接线与外部源、负载](filter-response.svg)

蓝色为本次选出的三个器件。`INPUT` 通过 3.3 kΩ 的 R1 接到中点，10 nF 的 C1 从中点接地，2.2 nF 的 C2 从中点串至 `OUTPUT`。灰色的信号源、50 Ω 源阻和 100 kΩ 负载是外部试验条件，换掉任何一项都应重算。

| 频点 | 要求 | ngspice 量测 | 距离该限值 |
| --- | ---: | ---: | ---: |
| 100 Hz | ≤ −12 dB | −16.0916 dB | 4.0916 dB |
| 2 kHz | ≥ −3 dB | −1.91104 dB | 1.08896 dB |
| 50 kHz | ≤ −12 dB | −18.9204 dB | 6.9204 dB |

**按图复算。** 三行各取该频点较不利的偏差组合。100 Hz 和 50 kHz 采用 `R1 = 3234 Ω、C1 = 8.5 nF、C2 = 2.53 nF`，2 kHz 采用 `R1 = 3366 Ω、C1 = 11.5 nF、C2 = 1.87 nF`。量测基准为 1 V 交流源 VS，包含 50 Ω 源阻造成的压降。用电容阻抗和分压关系便可独立检查。

```text
Z1 = 1 / (j · 2πf · C1)
Z2 = 1 / (j · 2πf · C2)
Zp = Z1 · (Z2 + RL) / (Z1 + Z2 + RL)
H  = Zp / (RS + R1 + Zp) · RL / (Z2 + RL)
G  = 20 · log10(|H|)
```

其中 `j` 为虚数单位，`f` 用 Hz，电阻用 Ω，电容用 F，`G` 用 dB。按最简线性模型独立枚举 R1、C1、C2 的八组容差端点，三个频点和表中量测值相差均小于 0.0001 dB。该比较仅涵盖八组端点和指定频点。

本次 ngspice 46 的原生日志还保留了一条 `can't parse 'vd': ignored` 警告。三个命名量测均有实际返回，并与上面的独立复算相符。复跑时先查原日志、网表、输出节点和读数。缺失量测不能用解析值代填。

`trials.json` 记录四个候选和淘汰原因。本次选中第 2 个，`trial-02/measurements.json` 可对照独立复算和原生量测。其他版本或平台先查自己的 `selected`，不要硬编码试验编号。

| 在输出目录里打开 | 想确认的问题 |
| --- | --- |
| `project/Design.kicad_sch`、`project/Design.kicad_pcb` 与同目录库表 | 元件实际接在哪里，封装与网络是否对上 |
| `ecad.json`、`layout.json` | 保存件复核了哪些对象，哪些原生规则及几何检查还不完整 |
| `knowledge-ledger.json` | 哪些要求影响了当前候选，哪些仍待人工确认 |
| `decision.json` 与 `manifest.json` | 结果属于哪一版，哪些数据足以复验 |

三个量测成立，本次总状态仍是 `needs_evidence`。观察到 `checks=graph_checked`、`native_status=coverage_incomplete` 和 `supply_qualification=pending`。本次 ERC、DRC 的报告计数均为零，但 `ecad.json` 的 `findings` 中仍有 `missing_severities`，因此不能据此签核整板。实物、物料和规则覆盖的缺口不能由仿真数值补齐。下一步检查频点间峰值、直流偏压下的有效电容和真实负载。若需要生成 AD 工程，还要准备匹配的器件资产及[单独的 AD 后端](../../skills/hardware/references/altium-multilayer.md)。

## 检查同时加载

```powershell
python -X utf8 skills/hardware/scripts/design_flow.py compose skills/hardware/assets/examples/coupled-ports.json --output-dir coupled-draft
```

[三路输入与两个接收器](../../skills/hardware/assets/examples/coupled-ports.json)的目标关系是 `M = 0.5 A − 0.5 B + C`、`N = 0.25 A + 0.75 B`。这里的 A、B、C 都是端口名称。源阻、输出带宽和负载同时参与选取。检查 `mapping`、`search.json` 和 `selected.json`，不要把接收器分别单测的结果拼成全链结论。

本次公开环境未提供原厂宏模型、实料快照与指定求解器，`decision.json` 记录 `trial.physical_dc=consistent`，终端摘要为 `dc=consistent`，外部实验次数为零，状态为 `needs_evidence`。改变接收器时，另存新修订并按旧清单摘要重放。[多端口试验与交接](../../skills/hardware/references/coupled-design.md)
