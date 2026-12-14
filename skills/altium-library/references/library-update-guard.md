# 共享库更新与中文回读

保存基线和副本的绝对路径及 SHA-256。冻结本次增改的完整显示名、内部存储、期望描述和确切允许改变的流。增补优先保留原库流的原始字节。成批处理先交一件试验，避免用全库解析器重新导出共享库。导入输出、候选副本、原库和回滚备份各用不同路径。

## 候选副本门禁

显式一脚多焊盘在 `links` 中附独立 `pin_map` 文件路径、`pin_map_sha256` 和明确的 `symbols`，与原有配对库 `peer` 及其摘要共同冻结。按[显式映射](series-and-mating.md#显式引脚与焊盘映射)核保存件，不能因重复焊盘或映射父记录异常而擅自改脚号。普通同号映射无需针表。

全库归类前先重核增量。源指纹变化后重算差异，尤其核引脚辅助文本流、封装来源、模型引用和别名重定向。分类优先看真实封装系列和物理规格，目录名、通用前缀和 duplicate 后缀只作线索。显示名称保留完整型号，内部存储键另核。未证明等价的条目保留原版本和复核原因。

批量归类或去重时，把分类移动与电气合并分开。前缀、同名和相似几何只用于找候选。合并前比较分部、逐脚序号与功能、实际文字记录及兼容表示、封装库来源与候选模型、当前选择、焊盘映射和嵌件摘要。任一身份冲突保留两个来源及差异表，不直接覆盖。迁移前后按源对象逐项核去向、引用与未选字段，另核源文件未变。

候选库、备份库和试验库用磁盘副本核对。需要验证 Components 放置效果时，使用独立的测试工程或 Altium 配置。向用户日常的 Components 已安装库清单加入临时库前，要取得用户明确许可，并在验收后按当次路径撤掉条目。正式放行后按授权从正式路径刷新，核对临时条目已清理。

更新已有正式文件时，在授权范围内用同一 CLI 准备并放行。先从原件和独立预期写策略 JSON，记录 `allowed_changes` 和适用的专项检查。作业目录必须尚不存在，并在拟用写入器的允许目录内。冻结返回的 `plan_sha256` 后，日常写入器只接收回执中的 `candidate` 路径，正式文件仍由 `release` 替换。

```powershell
python -B -X utf8 scripts/verify_candidate.py prepare TARGET.SchLib --policy edits.json --workspace WORK
# 用已有的离线 MCP 写入工具修改回执中的 candidate.SchLib。
python -B -X utf8 scripts/when_replaceable.py TARGET.SchLib --wait-seconds 30 --run python -B -X utf8 scripts/verify_candidate.py release WORK --expect SHA256
```

若目标可替换，可直接执行同一 `release` 子命令。回执的 `published_verified`、正式路径回读 SHA-256 和需保留的对象字段共同提供发布证据。编译器和原生工具必须把输出控制在隔离候选路径才可走此链。直接编辑或保存、后端直接写正式路径，以及跨文件事务不由此入口强制控制。

新作业可用 `verify_candidate.py baseline candidate --plan plan.json --plan-sha256 SHA256` 统一读取候选。编辑前冻结基线 SHA-256、目标路径及允许项，另存计划指纹。SchDoc 用 `allowed_changes` 逐项声明 `object`、`field` 和预期 `after`。以对象 UID、规范化父级和引脚身份为准，附 `schematic_text`、项目约定的 `grid` 或 `netlist` 证据。可用同一 JSON 回执辨认未授权、预期未实现及读取失败。

SchLib、PcbLib、IntLib 使用原有专项读回，分别放在 `library` 或 `intlib`，需要时以 `links` 附配对库和 STEP 条件。未能证明语义等价的二进制流按确切流身份与预期 SHA-256 比对。对原生重排仍需看归一化证据。受控单文件发布加 `--publish-to PATH --backup PATH`，核冻结的 `publish_target`、现行原件和候选。报告中的 `published_verified` 表示实际写盘后 SHA-256 匹配。原生界面、直接写入 MCP、跨文件事务和注册读回仍按具体工作流独立核验。

1. 新建和合并均保留采购 MPN、显示名与 Comment 原字符。文件名、OLE 存储名与显示名各自处理。内部键遵循目标 Altium 版本，`*` 等特殊字符用已验证的安全键，并检查长度、大小写和规范化后的碰撞。必须核索引、条目实际流和显示身份。兼容解析器有时会把存储键当成名，原生读取用于确认这类映射。
2. 每个库文件用下面的只读校验。计划中的流路径要逐个列出，没有通配符。允许表不能从整个实际差异自动接受。新条目和有意变更的旧条目均登记为目标，并按各自预期核查，SchLib 核索引与内部记录，PcbLib 核封装索引与实际 Parameters 流。非目标条目和未声明流、模型资源或关键原始数据掉失时，停在候选。
3. 用 `check_pin_pad_links.py` 核同号映射、明确的库引用和 STEP；多封装、多号映射按器件规则核。供料参数、姿态和几何按[封装放行核对](footprint-release-check.md)从保存候选回读。若新建磁盘库无基线，同样核名称、描述、引脚、焊盘和模型。
4. 变更内部键、Unicode 写法或共享库索引时，覆盖到候选副本原生重新打开，按具体授权获得原生读回。原生 API 需输入中文路径时，优先直接传 Unicode 路径。若桥接序列化不可靠，可以让原生程序从编码已验证的本地 UTF-8 BOM 文件读取；读回文档完整路径并核同一 SHA。列表面板可能缓存，打开的是另一个同名库或面板未刷新时分别报告。
5. 确定候选通过且取得共享库写许可后，按一组核所有基线和候选摘要。若用户或 AD 已改库、库仍打开无法安全替换、或任何回读不符，停止覆盖。保留可恢复的基线，各文件用同卷临时文件替换，成组替换失败时只对仍与本次候选摘要一致的条目回滚，发现并发变化时保留现状和证据交人工处理。再次从实际目标路径回读并记录摘要和条目清单。脚本本身只读。

```powershell
python -X utf8 -B scripts/check_library_update.py baseline.SchLib candidate.SchLib --plan edits.json
```

```json
{
  "targets": [
    {"name": "DEMO-2*5", "storage": "DEMO-2_5", "description": "线对板针座/2x5P/DEMO-2*5"}
  ],
  "allowed_stream_changes": ["FileHeader", "DEMO-2_5/Data"]
}
```

用带兼容 `olefile` 与 `altium-monkey` 的环境。SchLib 目标还可填写 `parameters` 对象逐项核独立参数，直接采用选型表导出值。退出码 0 为本脚本覆盖的离线核验通过，1 为存在差异或不符，2 为证据不可读。脚本面向保留原流的增补和局部更新，拒绝删除基线流。修复已有坏库或有意迁移存储时，另取已知有效的备份建候选。新增或变更 PCB 模型时要明确列出受影响的模型流，若共享模型索引变更，另核旧模型 ID 与负载仍可从旧封装提取。

## 中文写入与复制

同一份已核对 UTF-8 文字分别核对 SchLib 的索引描述、器件描述和独立参数，以及 PcbLib 封装描述。界面里的符号列表和 3D 卡片可能从不同库字段取值。出现问号时先读取磁盘逻辑字段，判断损坏发生在写盘、解析还是显示。保存后与预期按完整字符串比对，包含中文、单位、标点和原始 MPN。不要全局替换字节、用容错编码吞字符或把短路径当实际路径证据。兼容现有格式时采用已验证的 Unicode 字段；上面脚本检查 SchLib 的 `%UTF8%` 和 PcbLib 的 `UNICODE__DESCRIPTION`，后者按 UTF-16 码元还原。AD 独立参数与组件面板显示另读回对应字段。

中文写回有两套实际读取路径。对已确认使用简体中文兼容编码的本机 AD，在核验计划顶层传 `"legacy_encoding": "gbk"`，要求 Unicode 和兼容字节都与预期相同。PcbLib 还会逐项读 `Library/ComponentParamsTOC/Data` 的显示描述。SchDoc 同步后用 `scripts/check_saved_schematic_text.py <保存版.SchDoc> <预期.json>` 校验该批位号的组件描述、参数、源库及模型文本。预期文件包含 `legacy_encoding` 和 `parts`，`parts` 按实例 Unique ID 保存 `component_fields`、`parameters` 和可选的 `model_fields`。模型字段按模型名分组。预期文字来自选型或已验证源库；Unicode 回读、ERC、几何核对各自有独立范围，任何一种通过都不代替兼容字段与索引验收。

按这些实际存储位置逐项验收：

| 工件 | 要读回的内容 |
| --- | --- |
| SchLib | `FileHeader` 的器件索引、组件记录、独立参数和模型引用；验证 `%UTF8%` 与对应兼容字段 |
| PcbLib | 封装 `Parameters` 中的 `DESCRIPTION`、`UNICODE__DESCRIPTION`，以及 `Library/ComponentParamsTOC/Data` 的描述；对应 Components 列表及 3D 预览卡片 |
| SchDoc | 按 Unique ID 核 Comment、描述、独立参数、库路径、模型名及关联路径；受影响记录检查重复或旧值 |
| IntLib | 抽取实际嵌入源库按同样规则复验，和正式源库对应字段比对；重新注册后确认真实路径和版本 |

写入端从原始 Unicode 文本分别实现格式所需的两套表示。遇到兼容编码不可表示的字符，先确认该格式允许的无损存储方案和实际读取行为；原样保留 Unicode 内容并把经明确允许的兼容表示单列为预期。缺少兼容依据就停止发布。不要从写入候选、同一个优先读 Unicode 的解析结果或当前界面缓存反推预期。反向样本至少覆盖本次问题对应的坏数据，如字面问号、GBK 被解成西文、Unicode 与兼容值冲突、重复字段或旧索引。通过候选再核正式路径，原生重开核书签、列表、属性和预览中与任务相关的展示。显示问题只在文本正确后再查字体与缓存。

## 集成库和整页回归

先从工程实际实例和正式源库确定目标，冻结准确的器件名、描述、独立参数、源库、模型名和兼容编码。正式 IntLib 用同一计划复验已核候选和发布后的文件。检查器读取 `LibCrossRef.Txt`、各实际嵌入 SchLib 的 FileHeader、符号记录及全部参数、对应嵌入 PcbLib 和实际焊盘。一个当前 PCB 模型且引脚与焊盘同号的器件可直接使用该命令，多模型或显式脚号重映射另按器件规则验收。

```powershell
python -B -X utf8 scripts/check_intlib_text_and_links.py candidate.IntLib --plan expected.json --output forward.json
python -B -X utf8 scripts/check_intlib_text_and_links.py known-bad.IntLib --plan expected.json --output reverse.json
python -B -X utf8 scripts/check_intlib_text_and_links.py formal.IntLib --plan expected.json --output published.json
```

计划示例中的目录和内容均需换成核实后的原文与字面路径。

```json
{
  "legacy_encoding": "gbk",
  "targets": [
    {
      "name": "DEMO_C0603",
      "description": "贴片电容/10uF/25V/±20%·X5R",
      "schematic_library": "./trusted-reference/example.SchLib",
      "footprint_library": "./trusted-reference/example.PcbLib",
      "footprint": "C_0603_H0.8",
      "parameters": {"Manufacturer": "FH(风华)"}
    }
  ]
}
```

- **正向。** 中文描述、参数名和值、真实库路径、源库及嵌入模型逐项通过。比较嵌入与正式源库的引脚、焊盘及坐标，随结果记录文件散列。整页 SchDoc 重写时，`check_saved_schematic_text.py` 的 `parts[UniqueID].pins` 填“脚号 → NAME／DESCRIPTION 预期”，`document_fields` 填已知字体等文档字段。使用 `--preserve-pin-text-from baseline.SchDoc` 按组件 Unique ID、引脚编号、分部和显示模式核保留器件的未声明引脚文字，整页其它字段也按源记录和输出路径核对。
- **反向。** 用以前的坏 IntLib 或隔离副本中的损坏记录，分别验证兼容字段变为 `??`、正确 GBK 的引脚 Unicode 被误写为西文、索引正确但模型流指向错误封装、重复字段或旧索引。核错误落在注入的字段或模型，同一检查须拒绝并报告，功能或数据不可读的错误不计入回归通过。
- **保真。** 例如源引脚 `PE4/SPI1主入` 的 GBK 字节被按西文解码后会变成 `PE4/SPI1Ö÷Èë`，即使另一份兼容字段仍显示正确中文。任何整页重写都要拦截这种未选中对象的变化。ERC、封装预览或只读优先 Unicode 的接口各自只覆盖其读取范围，不能替代全字段编码与模型关联核验。
