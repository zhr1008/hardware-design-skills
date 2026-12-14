# BOM 批量工具

## 整批与成对核对

**同一批的版本核对。** 同图号、同明确版次的裸板和装配记录，即使放在不同 CSV，也要比对规格或描述中明示的单一外层铜厚。不同图号、不同版次、缺少身份或口径不明时不自动归并。发生冲突时回查对应图纸、层叠定义和板厂确认单。多项目同号或同版下有工艺变体时按真实工艺范围分批。

常规文件名数组保持兼容。两张表采用自定义名字时可用以下清单，顺序是含 PCB、去掉裸板行后的元件表。同前缀的标准双表仍自动核对。正式交接如有独立冻结记录，再在对象中增加 `sha256`，用 files 的每个相对文件名映射到冻结时的小写 SHA-256。只覆盖一部分或缺少预定配对文件会拒绝。不要在验收时用疑似被改的文件反生成预期摘要。

```json
{"files":["装配项目.csv","仅元件.csv","板材附表.csv"],"pairs":[["装配项目.csv","仅元件.csv"]]}
```

输出包括清单指纹、各文件指纹、预检问题和适用的双表、跨表及冻结问题。清单由任务确定，单件增补仍走单文件入口。

同一张表内，PCB 与 PCBA 若共用图号及版本号，工具会交叉检查规格和描述中明确的单值“外层铜厚 … oz”。冲突时返回对应行、版次和原值，回查同版叠层或生产资料，不能以多数票改值。缺版次、区间、多种工艺、其他单位或仅图纸标注时，另按实际制造文件核验。

在生成前按约定列清主表、附表和所需版本。每次从最终目录复核，预检返回码 0 时仍需读取 `export_ready`。用 `python scripts/verify_archive_batch.py delivery required.json`，清单是相对目录的 UTF-8 JSON 文件名数组，例如 `["A_含PCB.csv","A_不含PCB.csv","附表.csv"]`。核模板列序、保存字段、实际分类与每份文件指纹。清单中同目录同前缀的两种标准后缀均出现时，含 PCB 表应有一个裸板项，元件逐行逐格一致且层级均为 1。自定义文件名和多级导入另核对应关系。单份新增不强制派生整套文件。

遇到 `603`、`805` 等疑似丢零值时回核源表的文本或明确的补零格式，再按证据恢复。与同料已核实 C 号冲突时同步核身份。未解决的冲突阻止 V1 导出。用户还要求 ERP 导入验收时，须以系统导出重新核对位号分组、合计、封装、单位和渠道字段。脚本退出 0 仅确认声明的档案范围，1 是文件或配对问题，2 是输入或配置错误。

## 生成和预检

用 Python 运行 [bom_archive.py](../scripts/bom_archive.py)。省略 `--output` 时只读输入并返回预检 JSON。明确产物路径时，一次完成 V1 字段映射、按证据补 C 号、写入 UTF-8 BOM/CRLF CSV 并读回逐格核对。工具写入新文件，目标已存在时会请求另选路径。CSV 使用 Python 标准库。XLSX 使用本机 `openpyxl`，多表时指定 `--sheet`。

```powershell
python -X utf8 scripts/bom_archive.py BOM.csv
python -X utf8 scripts/bom_archive.py BOM.xlsx --sheet BOM --header-row 2 --output archive.csv
python -X utf8 scripts/bom_archive.py BOM.csv --column-map columns.json --evidence parts.json --output archive.csv
python -X utf8 scripts/bom_archive.py BOM.csv --profile bom-import --category-evidence categories.json --output import.csv
python -X utf8 scripts/bom_archive.py parts.csv --profile archive-pair --pcb-model DEMO-BOARD --pcb-spec "50 x 30 mm / 2 层" --output archive_含PCB.csv
```

默认 `archive` 生成单份档案并保留已给层级和渠道。`bom-import` 额外校验每行数量、1～5 级和父子顺序。`archive-pair` 只用于明确需要一级主档的场景，生成含 PCB／不含 PCB 的两份 UTF-8 CSV，PCB 型号保留一个 `-PCB` 后缀。板身份或技术规格缺失时补明确的 `--pcb-model`、`--pcb-spec`，品牌允许留空。指定 `--output-without-pcb`、PCB 补项参数或 `_含PCB.csv` 输出名时，沿用双表调用。两份目标均经预检，第二份发布失败时回撤本次已发布的第一份。

V1 预检检查名称、型号、技术规格、大类，电子元件还检查封装和位号。裸板品牌可留空，其他物料需要真实品牌。有图号的外协结构件必须以图号作型号。`启用`、`启动` 按原模板示例和文字分别接受，默认保持 `启用`。源记录明确 DNP 时，空状态可保留。已填数量须是非负数字，且 `bom-import` 每行必须有数量。`export_ready=false` 时先处理列出的问题。普通自定义模板按各自的映射规则处理。

V1 大类允许 `外购成件、电子元器件、标准紧固件、辅料、外协结构件、包装箱、办公用品、PCB、成品、组件、PCBA`。对已经用独立证据确认的归类，用 `--category-evidence` 提供记录。型号和品牌精确匹配；错误但合法的类别会报 `v1_material_category_conflict`。没有依据的行仍校验允许值，由经手人核实身份与分类。

```json
{
  "reviewed": true,
  "materials": [{"mpn":"DEMO-SPACER", "brand":"示例品牌", "category":"标准紧固件", "source":"已核实的采购记录或用户决定"}]
}
```

省略 `--template` 时读取随技能附带的 23 列 V1 模板。另有约定时传入以第一行为表头的 UTF-8 CSV。模板精确列名优先，其次匹配如 `MPN`、`Manufacturer`、`Package`、`Designator`、`Qty` 等常用源列。歧义时用 `--column-map` 显式绑定，例如 `{"型号":"原始订货号","规格":"初始规格"}`。只有明确要略过的列才在映射中填 `null`。工具会报告未使用的源列。已映射的 XLSX 公式、错误值和不能原样保留的日期要求先提供要归档的实际值。

位号、层级、数量、原有料号及人工业务信息保留原值和顺序。V1 将独立的 DNP 和变体附在同一行的备注。格式如 `0000` 的整数按 XLSX 显示保留前缀，数字 `603` 若已失去前导零则原样保留并标记核对。数量及层级取自源数据。预检 JSON 按类型列出问题数量，`--details` 可看全部行号。

源 BOM 未给状态列时，V1 对未标为不贴装的记录使用 `启用`。DNP 的显式否值（如 `FALSE`、`0`、`No`、`否`）在备注保留原样，仍按贴装记录填写默认状态。其他非空 DNP 标记保留供复核，状态留空。

单元格仅含「待核实」「待核查」「待核对」「待确认」「未录入」「未标注」时按空项处理。描述中半角 `/` 分隔的独立占位段也会清除，含网址或其他自由文本的混合描述交付前需人工检查。清除占位的行号和字段记入独立的 JSON 核查报告（`omitted_placeholder`）。人工复核时清除备注中的操作过程和核查话术，保留实际适用条件、配套件和有效商品链接。

可选的 `--evidence` 使用已核对的国内立创商品页资料。以下为结构示例，业务上需先核对来源：

```json
{
  "reviewed": true,
  "parts": [{"mpn":"DEMO-PART", "brand":"示例", "package":"0603", "lcsc_code":"C900000001", "product_url":"https://item.szlcsc.com/900000001.html"}]
}
```

只有 BOM 已有的完整型号、品牌及封装均精确匹配且 C 号唯一时，才填写空的 `MPN料号`。已有有效料号及其他供应商的业务信息原样保留。候选证据、参数化选型和有冲突的 C 号交器件专项，工具运行不联网。`status=verified` 表示归档文件可读且字段与本次映射一致，`issue_counts` 和 `issues` 供独立核查。
