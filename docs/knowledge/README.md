# 资料如何参与设计

[工程总图](../../README.md) · [13 张流程图](../architecture-guide.md) · [实际例题](../examples/README.md) · [验收](../validation/README.md)

**一份资料有用的标志，是它改变了接法、计算、约束或验证动作。** 例如给运放输出加一条长线，首先要判断新增电容落在反馈环内还是环外。安装一个更快的运放可能增加稳定性风险。此时最有用的交付是画清负载和反馈取样点，给出改变线缆长度的对照试验。

## 四种资料各自负责什么

```mermaid
flowchart TD
  A["任务、端口、工况与现象"] --> T["理论 · 选择模型和变量"]
  A --> D["设计参考 · 拓扑与参数"]
  A --> E["工程经验 · 反例与实验"]
  T --> C["写出候选、假设和核对动作"]
  D --> C
  E --> C
  L["原厂、标准与项目限值"] --> C
  C --> V["独立复算、读回原件或量测"]
  V -->|反例成立| A
  V -->|在范围内成立| R["记录条件、出处和剩余风险"]
```

| 资料角色 | 优先提取 | 不可直接推断 |
| --- | --- | --- |
| 基础理论 | 主导变量、近似前提、守恒与响应关系 | 特定器件在哪些条件下有保证 |
| 设计参考 | 原理图、元件选择理由、关键布局和量测口径 | 换电源、板层、工况后仍能达到原指标 |
| 工程经验 | 失败现象、被推翻的假设、改动和复验方式 | 表象相似就有同一个根因 |
| 约束依据 | 项目要求、准确 MPN 的保证值、有效标准版本、工厂能力 | 只看到目录、摘要或另一版次，就已经核过全部条款 |

[知识地图](../../skills/hardware/references/knowledge-map.md)按任务把同一份资料分配到不同角色。[11 域手册](../../skills/hardware/references/lifecycle-domain-index.md)按生命周期标出责任人和交接工件。[规则卡](../../skills/hardware/assets/review-knowledge/rules.json)用适用条件组织单项检查。三者可以交叉引用。

## 在公开包中能查到什么

从仓库根目录运行以下命令，不需要教材原件。

```powershell
python -X utf8 skills/hardware/scripts/knowledge.py status
python -X utf8 skills/hardware/scripts/knowledge.py rules --id analog-capacitive-load
python -X utf8 skills/hardware/scripts/reading_map.py show analog
python -X utf8 skills/hardware/scripts/knowledge.py sources AN2867 --limit 3
```

- 当前公开索引有 98 条审查规则、9 类规则主题、29 份引用书目，规则里有 123 条引用记录。另有 [177 个生命周期来源编号](../../skills/hardware/assets/review-knowledge/lifecycle-sources.json)。相同原件可能出现在不同索引，不能相加当成书的数量。
- `library_configured: false` 表示这份安装没有挂载与该入口匹配的个人全文库。可读规则摘要、工程方法、书目元数据、原页定位和公开样例。对涉及真实器件、图纸和标准限值的判断，要再取得对应版本。
- 用 `design_flow.py knowledge-audit` 查看当前材料的可用程度。缺正文时可能返回 `partial` 和退出码 2。维护完整资料库时才加 `--full`，普通任务无需全库校验。

## 让一条规则真正进入工作

以 `analog-capacitive-load` 为例。

| 环节 | 应做的动作 | 会改变什么 |
| --- | --- | --- |
| 规划 | 把板内走线、连接器、最长线缆、后级输入和探头分开列入负载 | 确定输出端要覆盖的电容范围与工作点 |
| 设计 | 比较直驱、输出隔离和调整反馈取样点。筛查稳定性及接收端建立要求 | 决定是否需要隔离电阻、补偿、缓冲或预留位 |
| 审查 | 从保存图沿实际引脚追到接收器，读元件容差、回流和故障状态 | 发现原理图中的反馈位置与计算假设不符 |
| 改版 | 换运放、连接器、线缆或采样负载后回查依赖 | 让相关稳定性、动态误差与时序证据失效 |
| 验证 | 固定激励与实际负载，比较驱动端和接收端的阶跃、振铃及窗口末端误差 | 检查用错测点、波形削顶或模型失配 |
| 排障 | 单独改变线长、探头接法或输入负载，记录相反解释的预期 | 区分电路本身、连接方式和测量伪影 |
| 放行 | 对照目标版次、料号与极限工况，保留未实测角点 | 只关闭已有证据覆盖的条件 |

具体实现见[原页与失败复验](../../skills/hardware/references/knowledge-in-design.md)和[工程验算](../../skills/hardware/references/engineering-budgets.md)。实际有源器件不满足近似前提时，应升级到适用的宏模型、寄生分析或台架，不能靠减小计算步长就消除模型缺口。

## 自己的书、案例和参考工程怎么接入

1. **核来源和使用权限。** 保存同一版的原件、文档编号与 SHA-256。参考板还要记录工程修订、目标角色、文件清单及授权范围。同一份以太网供电手册里的供电端和受电端不可串用。
2. **在维护窗口预处理。** 有文字层时先提取，扫描件按页做 [OCR 与页码对照](../../skills/hardware/references/ocr-books.md)。保留原件和图。对关键页检查物理页、印刷页、图号、单位和上下文。检索时不临时 OCR。
3. **先在独立目录核对。** 按[文件结构和查询约定](../../skills/hardware/references/engineering-knowledge.md)准备清单、附件、逐页文字和索引。`--library` 接受符合结构的库根，不能把任意 PDF 文件夹直接当成已建库。保持附件在库根内，搬迁时连同索引和目录结构一起验证。
4. **需要语义补查时再装模型。** [维护说明](../../skills/hardware/references/semantic-maintenance.md)列出固定模型、分词器、摘要和预计算索引。工作态优先按准确料号、标准和资料入口找。没有准确入口时，只有已配置语义库的环境才尝试近似补查。定位到页后必须重新核对原件。阈值不能跨模型照搬。
5. **检查实际作用。** 在工作态查看 `knowledge_screen`。生成设计后对照 `knowledge.json`、`knowledge-ledger.json` 与试验记录。能检索到、能读原页、能自动检查和已满足验收条件是四种不同状态。

## 缺资料时如何继续

把缺口写成具体问题，附工作条件、候选机理和需要能证伪它的图或表。先查已有资料，必要时再查公开原厂文件。新资料使用 [evidence_intake.py](../../skills/hardware/scripts/evidence_intake.py) 的准备、提议和暂存路径，在明确维护时更新。来源冲突、受限文档及仅有目录的标准保持相应状态。

对可复现的失败，保留同一版输入、改过的变量、修正前后的独立量测和适用范围。`lesson-candidate` 只覆盖指定模拟试验的候选经验。布局经验用[项目记录脚本](../../skills/pcb-layout-review/scripts/record_lesson.py)单独留下。复核通过后，才将可迁移的方法写入规则或经验库。不要把工程私有网表、截图、图号或原书全文加入公开包。
