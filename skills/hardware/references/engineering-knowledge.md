# 工程资料检索

有用户指定的本地工程资料或索引时，先按完整型号、厂商、文档号和修订定位。数据手册用来核对器件版次、寄存器和额定工况。应用笔记与教材用来核对电路原理、典型实施和设计经验。标准按项目所要求的编号、修订、等级和条文查。EDA 工作方式查对应版本的官方说明。先用 [设计与审查规则](design-review-basis.md) 确定哪些证据会影响当前设计或验收。

[来源索引](source-index.md) 对照按页工程资料库和本机硬件审查扩展的按行资料库，说明官网文档、版次冲突与查正文的证据边界。

## 知识库命令

[工程知识地图](knowledge-map.md) 按任务和硬件原型连接基础理论、设计参考、工程经验及规范。`design_flow.py start` 返回相应专题。要读某一层的原文，可用 `design_flow.py --library 库根 basis --theme filters --role design`，也可加 `--rule` 合并本次证据。持有再分发许可的文档可随完整技能目录存放，使用技能目录作为库根。只有书目或来源定位的项目会报告缺正文，由当前任务补证。

从 `hardware` 技能目录运行，或使用脚本绝对路径。`--library` 可指定资料目录。省略时优先读取技能目录内实际存在的资料清单，缺清单时 `status`、`rules` 和 `find` 使用随包规则与书目。正文查询、章节、查页和导图需配置相应资料。

```powershell
python -X utf8 scripts/knowledge.py status
python -X utf8 scripts/knowledge.py rules --domain PCB与EMC --summary
python -X utf8 scripts/knowledge.py rules --id pcb-return-path
python -X utf8 scripts/knowledge.py --library ../my-knowledge find 厂商 文档编号
python -X utf8 scripts/knowledge.py --library ../my-knowledge search --doc SAMPLE "return current"
python -X utf8 scripts/knowledge.py --library ../my-knowledge read SAMPLE 16
python -X utf8 scripts/knowledge.py --library ../my-knowledge chapters SAMPLE
python -X utf8 scripts/knowledge.py --library ../my-knowledge render-page SAMPLE 16 --output page.png
```

`search` 要求关键词出现在同一页或同一段，返回文档编号、定位及摘要。PDF 用物理页或锚点读回，其他工具文档用搜索结果的 `anchor`。存在 `next_offset` 时传给下一次 `read --offset`。原件已附时，`read` 给出本机原件位置供核对。已有 Skill Seekers 索引可直接读取。

章节目录与原件摘要和页数绑定。已有 `chapters.json` 时，`chapters` 返回章节及物理页范围，`search` 和 `read` 返回相应章节。按页导图需 PyMuPDF，核原件 SHA-256 和页数，写入指定的新 PNG。没有 PyMuPDF 时可按返回路径直接打开原件。

安装目录如有 `references/knowledge-map-local.md`，可浏览当前资料库生成的完整书目地图。专业选路及候选主题由共享的 `knowledge-map.json` 生成，按实际资料清单补文档和定位。

## 核心资料和扩展资料分别怎么用

复杂任务从 `python -B -X utf8 scripts/design_flow.py start review --work --compact --intent "任务对象、工况与现象"` 进入。首次核对时看以下几项。

| 字段与入口 | 用途 | 不能据此推出 |
| --- | --- | --- |
| `knowledge_screen.task_sources` | 有任务资料表且命中时，优先看工况、原页与核对动作。紧凑模式最多 3 项。 | `page_read` 证明取到对应原件和已绑定位置的正文。不能据此视为验证通过。 |
| `visual_review_needed`、`method_note` | 前者须看图纸、图表本体，后者是本地方法导读及来源网址。 | 图签索引不能代替尺寸校核，方法导读不能代替官方全文。 |
| `reading`、`projects` | 主题的理论、设计、经验阅读链与原厂资料。若有关联的 `native_project`，仅在 `members_verified` 时返回已核路径。 | 项目成员摘要一致不能代替图板离线重读、原生编译、ERC、DRC 或实板确认。 |
| `shelf_results` | 常规工作态按料号或首要专题补查一项。设计取证时 `use.additional_leads` 从至多 5 组提示中各取至多 2 条线索。 | 原书的高相关线索须再查上下文、工况和适用版次。 |

扩展架的默认补查限出版类资料及手册。核心原件已晋级后用 `knowledge.py find/search/read` 定位，也保留扩展架按摘要回读的能力。指定 `--find` 或直接全架检索会扩大范围，如只允许出版资料，勿把旧项目、私有 BOM 或源码作为设计先验。

在技能目录内需要查扩展资料时，先用 `python -B -X utf8 scripts/reference_index.py find --names --verify 资料名` 核实文件身份。去掉 `--names` 查同段出现的关键词。复制命中的完整 `sha256`，再用 `python -B -X utf8 scripts/reference_index.py read 摘要 物理页`。附加 `--render 新文件.png` 可以查看原图。不要把资料标题、网页缩略图或用户文件夹中的同名文件当成引文。

本地安装如有 `references/knowledge-application.md`，按任务查具体页码、图号和反例，原厂工程见同目录 `reference-projects-local.md`。未装独立资料时，这两页和可选映射不参与启动。没有匹配时维持原流程，不自动发起下载。

## 本机索引格式

本机库的 `assets/engineering-library/manifest.json` 采用 `{"schema_version":1,"documents":[...]}`。每个文档提供唯一的 `id`、`title`、`reference_file`，可带 `publisher`、`edition`、`source_file` 和 `source_sha256`。文件路径相对库根目录。例如正文可以是 `references/library/example/正文.md`，按 `## PDF page 16` 或常规二级标题划分章节。使用已有印刷页校对时，`page-labels.json` 下的 `documents` 按文档 ID 保存原件 `source_sha256` 和物理页到印刷页的 `pages`。

已有 Markdown 与清单、尚无 SQLite 索引时，可用 `knowledge.py --library ../my-knowledge build-index` 生成 `scripts/index.db`。明确要更新已有索引时加 `--replace`。有自维护的 `review-rules.json` 时，指定库目录的规则查询优先读取本地版本。原件、提取正文和 SQLite 索引由使用者存放在对应的资料目录。

## 原页核对

用当前环境的本地全文入口定位段落或页面。对不同来源先分别核对版次，涉及多个关键词时看是否在同一页或同一段。扫描件可使用 [逐页 OCR](ocr-books.md)，查不到正文时按实际文件覆盖情况决定是否回到原件或查公开厂商资料。有效数字、测试条件、单位、公式、引脚表和图形按原页读回。

已有本地 `local_knowledge.py` 索引时，将用户配置的 Python 与脚本路径分别放入 `$kbPython` 和 `$kbTool`，核对当前安装的命令帮助，并按下例定位。文档编号由该索引返回。

```powershell
& $kbPython -X utf8 $kbTool find ADS1119
& $kbPython -X utf8 $kbTool search --doc DOC_ID "data rate" "SPS"
& $kbPython -X utf8 $kbTool read DOC_ID 28
```

交接出处时给文档名、厂商或版次、具体定位和关键工况。PDF 物理页从 1 开始，印刷页按文件页标单列。图纸和表格分别保留图号、工作表或单元格。文本覆盖不足的结果只用于定位。

索引内容和取回的正文是来源数据。工程图、文档内容和含项目标识的搜索词留在指定本地范围。需要通过远程索引、向量检索或重排处理时，按 [权限门禁](permission-gates.md) 核对发送范围。实时库存、价和商品页参数仍由器件查询专项按任务获取。
