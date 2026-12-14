---
name: altium-pcb-review
description: 只读审查 Altium Designer 的保存版或已获准现场板卡，核对连接、叠层、关键网、规则、机械装配和 DFM 证据。
---

# Altium 板级审查

当长度统计与原厂表格不一致时，从 [保存板几何读取器](../pcb-layout-review/scripts/reference_geometry.py) 核同版网名、焊盘、直段、圆弧与层变换。用[布局对照方法](../hardware/references/knowledge-in-design.md)复核范围。只读离线，不把同网总长当成端到端时延。

[多层板的反馈与回流](../hardware/references/port-synthesis.md)要看实际铜路、转角、未布通、参考开窗与回流孔。记录真正启用的内层、完整层序、模型与来源。不得把另一工具的 DRC 当 AD 的检查。

核对[独立 AD 项目](../hardware/references/altium-multilayer.md)时按实际层序、区域开窗及模型核实，排除游离走线误归覆铜、器件同名错绑和回流孔缺口。独立导入可交叉验证，原生现场 DRC 与前台动作仍须授权。

涉及写入或派生制造工件时，按[保存态回读](../hardware/references/saved-design-readback.md)逐项核对同版真实工程及原生报告，记录回执、写入结果和实际覆盖。

板上白模和整板 STEP 交付按[板级外观核验](../altium-library/references/board-step-release-record.md)从正式 PcbDoc 的位号追到模型 ID、嵌件哈希和覆盖色。按指定范围核原生视口，交付整板 STEP 时另核同版导出及 CAD 重开。

工程审查承接 [风险与交接](../hardware/references/design-workflow.md)，输出当前板身份及可定位的网、层、回流和制造覆盖。保存态缺项先报告，升级仍须按权限。

## 证据分层与制造复核

- 按当前 `.PrjPcb` 的板及变体核已保存实例，分别记录 SMT、THT、DNP 和实际面别。批查若有 `truncated` 要补齐所问对象。板层与封装名只定位布件，SMT/THT/DNP 从同版封装、变体及装配数据补证。只问哪块板背面有器件时，直接交板名、位号和类型。钢网购买面别由装配方案和焊膏层决定，交 [制造与采购](../hardware/references/route-matrix.md#原理图pcb-与后续停点)继续判断。
- 规则审查核优先级、目标查询和对象实际生效值。检查相邻焊盘阻焊桥时，可先用铜边间距减两侧朝间隙的开窗扩展量；旋转、异形、局部开窗和阻焊桥合并以实际开窗几何为准。将板厂可承诺下界、板文件规则和同版 Gerber 证据分别记录。机械孔或隔离区的局部例外按明确对象限定。
- 机械层角色要从实际导出配置确认。候选板框、槽和孔交制造端核实际输出；仅有包络读回时，保留轮廓闭合、内部多余闭环与钻孔和镀层的证据缺口。
确认目标 `.PcbDoc`、项目身份、版次和保存态，优先用现有磁盘文件、报告和原生导出建立证据。只盘点板文件时直接运行 [保存文件读取](../component-sourcing/scripts/inspect_saved.py)，需要图纸上下文时用 [保存工程批查](../altium-schematic-review/scripts/inspect_saved_project.py)。

1. 盘点层叠、板框、器件、焊盘、网络、走线与规则来源。把关键发现定位到层、网名、位号、坐标或规则。
2. 结合用途检查回流、去耦路径、敏感模拟与干扰源隔离、载流和保护、板边及安装孔、连接器方向、装配与可测性。具体尺寸以实际板、制造合同和设备资料为准。
3. 使用已存在的 DRC 或已准许的定向读取时，核对规则、实际运行时间和覆盖。证据不够时单列需补查项。对原生编译、模态检查、现场桥接和 UI 按 [权限门禁](../hardware/references/permission-gates.md) 停在相应授权点。
4. 交付按严重性排列的问题、定位、证据和复核办法。规则或设计修复由板级实现专项承接并对照新旧版读回。
