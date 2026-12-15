# 怎样复验一个结果

[主页](../../README.md) · [可重复示例](../examples/README.md) · [后端说明](../backends.md)

有三个容易混淆的问题。命令是否执行过，目标文件是否真的变了，结果是否满足原要求。一次验收应分别回答这三问。

## 从哪里读结果

| 看什么 | 能证明什么 | 仍需核对什么 |
| --- | --- | --- |
| `infer` 的 `proposed` | 输入约束下找到一个候选 | 实际电气工作区、模型、选料和负载 |
| `knowledge.json` 与 `knowledge-ledger.json` | 哪条依据被发现，哪些检查真正执行，哪些只有提示 | 原件适用性、未覆盖条件和项目的独立证据 |
| `graph.json`、`ecad.json` 及实际保存件 | 实际器件、引脚、网络和目标文件的对应关系 | EDA 编译、ERC/DRC 范围、未保存状态 |
| `trial-*/measurements.json` 和网表 | 在指定模型、激励、负载和取样窗下，量测是否达标 | 模型缺口、板上寄生、器件离散和样机数据 |
| `sourcing.json`、`engineering-bom.csv` | 候选物料与已取得的渠道证据 | 同型号同封装、价格时效、可售数量及批准的替代条件 |
| `sourcing-lock.csv`、`release-manifest.json` | 指定版本与变体下的采购及制包记录 | 源件变更、工艺和外部操作授权 |

具体工件由相应命令生成。未运行的后端可能没有文件。`coverage_incomplete`、`not_executed` 和 `needs_evidence` 分别提示覆盖不全、未执行和需补证。不能将其折成同一个通过率。

## 做一次可追溯的核验

下列输入来自自己的项目。`--formal` 保留原报告和执行状态，给复核者统一的证据字段。将 `evidence.json` 换成实际保存的证据文件。

```powershell
python -X utf8 skills/hardware/scripts/hardware_tool.py kicad-report-check board-drc.json --kind drc --formal
python -X utf8 skills/hardware/scripts/hardware_tool.py bench-check limits.json --measurements measurements.csv --formal
python -X utf8 skills/hardware/scripts/evidence_adapter.py validate evidence.json --verify-artifacts
```

1. 从独立需求或图纸写出应检查的对象和判据。避免把同一导出结果抄一遍充当期望值。
2. 对照 `execution_status`、`mutation_outcome`、`verification_status` 与 `evidence_stage`。看实际检查和跳过项，追溯源文件 SHA-256。`no_reported_findings` 仅代表这次报告没有列出问题。
3. 确认正式检查使用的版次、变体、工况、判据和测点定义仍然相同。只改了阈值也要重核旧回执。正式 `assess` 返回 0 表示所需工程证据覆盖，1 表示明确阻断，2 表示缺项或无法确认。采购、更新项目状态和操作设备分别核权。
4. 保留反例。例如验证 BOM/CPL 时，故意把副本中的顶面器件改到底面，确认预检因该面别矛盾拒绝。路径打不开或缺依赖不能充当反例通过。

见[证据规约](../../skills/hardware/references/evidence-and-backends.md)、[系统契约](../../skills/hardware/references/system-contract.md)和[保存件回读](../../skills/hardware/references/saved-design-readback.md)。

## 在自己的环境中复现 CI

从检出的仓库根目录运行。建议用独立虚拟环境。依赖安装需要网络，后续包检查和基础测试可离线运行。

```powershell
python -X utf8 -m pip install -r requirements-dev.txt
python -X utf8 scripts/validate_bundle.py
python -X utf8 scripts/check_publication.py --tree HEAD
python -X utf8 -m pytest -ra tests skills/schematic-analyzer/tests skills/hardware-project-library/tests
python -X utf8 skills/hardware/scripts/hardware_tool.py list --json
```

[工作流](../../.github/workflows/check-bundle.yml)在 Windows、Ubuntu 上执行。`validate_bundle.py` 核元数据、包内相对路径和 Python 语法。`--tree HEAD` 校验提交树，`--staged` 校验暂存区。标签构建另以 `--release-tag` 比对提交中的 `VERSION`。发布扫描只接受既定路径和格式的架构总图，不能用它判断所有第三方内容都获准分发。

原生检查需要实际可用的依赖。可在本地为测试指定 `HARDWARE_TEST_KICAD_CLI`、`HARDWARE_TEST_KICAD_PYTHON` 或 `HARDWARE_TEST_NGSPICE_CLI`。KiCad 需要支持相应功能和文件格式。CAM 验证另需 Gerbonara。缺依赖、样件或系统短路径别名时保留 pytest 的逐项跳过原因。脚本桩只验证接口处理。实体设备不在这些命令的验收范围内。

## 上游原板夹具

原理图专项的层级、查询、缓存和运行时配置测试可使用临时生成的 KiCad 工程。需要核对上游原板的 13 项回归另用 Denali（11 项）和 E1005_v01（2 项）。例如 Denali 要能在 `RK3576.kicad_sch` 的工程层级中读到 U36 的完整料号和 `/FPCIO/FPC_I2C_SCL`。E1005 用例核对层级标签、页名和全部匹配项。官方 Sticky PDF 和 STEP 可协助识别板卡，运行这些用例还需要对应版次的原生 KiCad 工程。[上游固定提交](https://github.com/Seeed-Studio/ai-skills/tree/32a1f21b834bcb08bd273e155d70257dd3d5dbef) · [Sticky 官方硬件资料](https://www.seeedstudio.com/sticky/docs/zh/device-guide/hardware-overview/)

取得两套原工程后，将含子图的完整目录分别放在同一夹具根的 `denali/` 和 `E1005_v01/` 下，让 `kicad-cli` 在 PATH 中可用，然后运行专项。显式指定的夹具路径出错时测试会报错。默认环境缺原板时，pytest 逐项显示跳过原因。

```powershell
$env:SCHEMATIC_ANALYZER_TEST_DATA = (Resolve-Path ./board-fixtures).Path
python -X utf8 -m pytest -ra skills/schematic-analyzer/tests
```
