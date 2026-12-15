# 硬件批处理用法

从 `hardware` 目录运行下列命令，或使用脚本的绝对路径。输出适合直接交给下游程序或简短汇总。已有明确输入与许可的任务可以直接运行。在子命令前放 `--plan` 可查看固定脚本、直接传入的文件、下发的参数、输出及风险级别。专项在执行阶段验证输入内容和依赖，例如 AD 工程清单内的成员、制造清单内的工件和默认 BOM 模板。Windows UNC、映射网络盘及路径中的符号链接或 Windows 重解析点会被拒绝。请指定实际本机路径或已有的本地副本。

```powershell
python -X utf8 scripts/hardware_tool.py list
python -X utf8 scripts/hardware_tool.py list --json
python -X utf8 scripts/hardware_tool.py ad-saved "D:/project/Board.PrjPcb" --kind schematic --designator R12
python -X utf8 scripts/hardware_tool.py ad-saved "D:/project/Board.PrjPcb" --document "sheets/Power.SchDoc" --json
python -X utf8 scripts/hardware_tool.py kicad-report-check out/board-drc.json --kind drc
python -X utf8 scripts/hardware_tool.py kicad-native-check board.kicad_pcb --output-dir out/kicad-run
python -X utf8 scripts/hardware_tool.py spice-run experiment.json --output-dir out/spice-run
python -X utf8 scripts/hardware_tool.py bom-archive BOM.csv
python -X utf8 scripts/hardware_tool.py bom-archive BOM.xlsx --sheet BOM --evidence reviewed-parts.json --output out/archive.csv
python -X utf8 scripts/hardware_tool.py bom-archive BOM.csv --profile bom-import --category-evidence categories.json
python -X utf8 scripts/hardware_tool.py selection-export selection.json --output out/ad
python -X utf8 scripts/hardware_tool.py selection-export selection.json --output out/ad --xlsx-only
python -X utf8 scripts/hardware_tool.py sourcing-lock-check sourcing-lock.csv
python -X utf8 scripts/hardware_tool.py assembly-check out/BOM.csv --cpl out/CPL.csv --exclude R12,C9
python -X utf8 scripts/hardware_tool.py release-check out/release-manifest.json
python -X utf8 scripts/hardware_tool.py bench-check validation/limits.json --measurements validation/results.csv
```

## 固定命令契约

以下命令从已给工件进入专项。按目标使用一条或一组，日常单件查询无需运行批次核验。

```text
python scripts/hardware_tool.py bom-archive source.csv --profile archive-pair --output assembly_含PCB.csv
python scripts/hardware_tool.py bom-batch-check required.json --root delivery
python scripts/hardware_tool.py library-link-check parts.SchLib --pcblib parts.PcbLib --symbol CONTACT --pin-map pin-map.json
python scripts/hardware_tool.py board-step-check board.PcbDoc --inventory --all-placed --summary
python scripts/hardware_tool.py board-step-check board.PcbDoc --inventory --target J1=2 --source-step connector.step
python scripts/hardware_tool.py board-step-check board.PcbDoc --inventory --target J1=2 --target U1=1
python scripts/hardware_tool.py board-step-check board.PcbDoc --receipt receipt.json --step board.step --target J1=2 --target U1=1
python scripts/hardware_tool.py ad-saved drawing.WirDoc --expected-wires wire-plan.json --require-open-end-plan --summary
python scripts/hardware_tool.py wiring-label-check labels.json --drawing drawing.WirDoc --expected-wires labels-plan.json
```

成对输出默认派生同目录的 `_不含PCB.csv`，也可用 `--output-without-pcb` 指定。保存态整批对照[预定清单](../../bom-material-archive/references/bom-archive-tool.md)。对板上每个目标按原件及验收要求选颜色下限。先看[实际位号和嵌件](../../altium-library/references/board-step-release-record.md)，再核视口与导出件。导线的两项严格选项用于裁线或同版图面验收。

用 `ad-saved assembly.WirDoc --baseline before.WirDoc --expected-wires wires.json --summary` 从磁盘核验导线端点、分支及已声明的属性改动。移除 `--summary` 可展开逐线明细。纸面遮挡另用原生字体外框导出核对。

工位图批填后，将原生导出的逐线快照交给 `wiring-label-check after.json --baseline before.json --expected-wires expected.json`。项目采用沿线排版时再加 `--project-follow-style`。输入及验收范围见[接线图与线束](wiring-diagrams.md)。原理图放置后可用 `ad-saved Sheet.SchDoc --placement --designator U1` 读实例 UID、来源库、全部封装选项和当前选择，对照原库及指定位号。

| 子命令 | 执行与停点 |
| --- | --- |
| `ad-saved` | 只读已保存文件。项目调用按工程成员批查，可按文件和位号收窄，默认简要报告，`--json` 输出结构化明细。报告缺失、越界及无法解析的成员。保存态证据用于结构盘点，原生编译、ERC、DRC 和活动编辑态分别按各自入口处理。 |
| `wiring-label-check` | 核对导线编号、属性、标签几何外框和基线差异。对照原生工件时给出 `--drawing` 和同版快照。裁线资格另核空端方案。 |
| `library-link-check` | 对照原理图库与封装库，核实引脚至焊盘的实际映射。独立 STEP 与颜色要求按交付范围另传。 |
| `board-step-check` | 按位号读回 PCB 的模型和覆盖色。清点目标后再核整板导出，视口外观需独立确认。 |
| `kicad-report-check` | 只读已有 KiCad ERC/DRC JSON。识别报告类型，核对问题、排除和覆盖范围。 |
| `kicad-native-check` | 在新建隔离目录运行保存态 ERC/DRC，保留原文件、配置、报告和执行证据。`--plan` 先查看直接输入和输出范围，执行时由 [KiCad 专项](../../pcb-layout-review/references/kicad-native-checks.md) 解析库表和工程依赖。 |
| `spice-run` | 使用 [SPICE 专项](../../design-and-review-circuit/references/spice-readback.md) 在新建隔离目录运行用户指定的已核对网表和模型，按约定量测限值输出证据。 |
| `bom-archive` | 预检返回缺项与冲突。指定 `--output` 后由物料档案专项生成 UTF-8 BOM/CRLF CSV 并读回。详见 [BOM 批处理](../../bom-material-archive/references/bom-archive-tool.md)。 |
| `bom-batch-check` | 用事先给定的清单验收整批物料档案，核对冻结摘要与包含或排除 PCB 的成对输出。 |
| `selection-export` | 复用 [选型导出器](../../component-sourcing/references/ad-selection-export.md)。可用 `--draft --write-rows draft.json` 从候选保留证据并形成待核对底稿，正式出表使用已核对 JSON。Excel 按显式参数生成。更新已授权的现有表时加 `--replace-output`。 |
| `sourcing-lock-check` | 核对已有资格表的字段、数量与证据时效。表内证据与本次真实供货查询各按实际记录。 |
| `assembly-check` | 只读同一冻结版次与装配变体的 BOM 和 CPL。核对双方位号、重复、缺漏及 CPL 的层面、坐标和角度字段。只把已确认的不贴装位号传入 `--exclude`，实际焊盘方向和坐标原点由独立 CAM 或供应商预览复核。 |
| `release-check` | 校验已有制造包清单、版次、尺寸和哈希，重新核对所列制造 BOM/CPL，并校验装配核对记录与工件哈希一致。CAM、DRC、上传和下单由相应专项处理。 |
| `bench-check` | 按既有验收限值 JSON 逐项核对测量 CSV。先确认表头、单位和工况符合专项契约，停在结构化结果与实际证据缺项。设备取证由台架专项按许可执行。 |

脚本只向选中的本机专项传递固定参数，保留下游退出码和报告。对于字面输入、重名文件、缺项或权限错误，依返回的具体原因决定后续动作。一次任务只读取匹配项的帮助或引用即可。

### 如何少查一次又不漏项

- 单目标先查位号。整板或未知覆盖范围直接用 `--all-placed --summary`，由保存 PCB 确定对象集合。按载荷和覆盖状态分组后，选对应位号与来源比对。整板交付仍需独立验收单。
- [库链接检查](../../altium-library/references/series-and-mating.md#显式引脚与焊盘映射)复用同一专项脚本。没有显式映射时省略 `--pin-map`。按需传 `--min-step-colors 2`。本命令返回专项文本和退出码，0 只表示指定范围的离线核对通过。
- 只读历史导出可以单跑图面检查。交付时传 `--drawing` 读实际 UID、线规、折点及标注锚点。旧字段按有依据的编码传 `--legacy-encoding`。缺同版来源指纹时禁止补签。
- [整批物料档案](../../bom-material-archive/references/bom-archive-tool.md#整批与成对核对)可按原数组预检，自定义双表名用显式 pairs。交接有冻结版本时提供摘要。普通单项查料不启动批次检查。

## 复用已有入口

- 固件根据工程文件进入匹配的构建专项。已启用 `workflow` 时先核脚本帮助和范围，公开包中的 `workflow_runner.py` 只提供流程预览。实际动作分别核项目、目标、探针、端口和本次生成的固件，设备写入按 L3。
- SPICE 批量扫参与输出量测用当前暴露的 `ltspice-mcp` 的 `run_experiments`，将案例、参数变化和量测一次提交。检查输入网表和导入项，按实际仿真和窗口副作用核对权限。
- 有已配置的标准阻容索引时，先做 [按料号或规格的查询](../../component-sourcing/references/sourcing-queries.md#标准库优先与外部检索)。需要实时库存、价格或缺失字段时，用对应渠道的聚焦只读工具。下载、导出和现场工作按用户实际要求触发。
- `selection-export INPUT --mating-parameters 配套.json` 从已核对的选型 JSON 输出独立 AD 配套字段，可与 `--output` 一起用。
- `selection-export INPUT --link-only --output out/part-link` 只写商品链接 TXT。普通查料在正文直出。
- `bom-archive` 默认单份档案，双表显式加 `--profile archive-pair`，分层导入用 `--profile bom-import`。整批验收使用独立清单，不能由已生成文件反推清单。
- ADC 建立误差和 PDN 目标阻抗用 [工程预算](engineering-budgets.md) 的离线计算。
