# 可选运行依赖

[回到主页](../README.md) · [按任务选流程](workflows/README.md) · [验证方法](validation/README.md)

**先看交付物。** 手里已有一份 DRC 报告，可以先用报告检查器。只有需要从设计源重新运行原生检查时，才需要对应版本的 KiCad 和完整工程依赖。

## 看懂本机状态

```powershell
python -X utf8 skills/hardware/scripts/backend_doctor.py
```

[诊断脚本](../skills/hardware/scripts/backend_doctor.py)按[后端声明](../skills/hardware/assets/backend-contracts.json)核对 `kicad-cli`、`altium-monkey`、`components`、`ngspice` 和 `gerbonara`。下面是不同层面的证据，不能由前一项自动推出后一项。

| 字段 | 可以据此说什么 |
| --- | --- |
| `declared` | 包中定义了这个接口。 |
| `installed` | 在这次探测范围内找到了可用安装或版本依据。PATH、Python 解释器和指定路径会影响结果。 |
| `connected` | 有连接状态证据。CLI 本身不一定适用，空值保留未知。 |
| `call_verified` | 有对应调用的验证记录。读取版本不能证明指定工程能成功运行。 |

版本探测可能执行后端的版本命令。MCP 状态使用已有观测记录。只写在配置文件中的服务，不能直接当成当前会话可调用的工具。[参数和回执格式](../skills/hardware/references/evidence-and-backends.md)

## 按目标准备环境

| 想做什么 | 随包入口 | 何时需要补充环境 |
| --- | --- | --- |
| 查规则、工作态和定量模型 | [工作态](../skills/hardware/references/engineering-work.md)、[验算](../skills/hardware/references/model-checks.md) | Python 3.11+ 可跑基础入口。项目的限值、原件和角点条件由使用者提供。 |
| 查资料和回看原图 | [知识库](knowledge/README.md) | 全文需自己的清单、原件与索引。PDF 渲染需 PyMuPDF。文字提取、扫描页 OCR 和索引重建在维护时做。 |
| 用问题找资料 | [离线语义工具](../skills/hardware/references/semantic-maintenance.md) | 另备已校验的本机模型、分词器和两级向量。编码需 NumPy、ONNX Runtime 与 tokenizers。没有模型仍可查公开规则。 |
| 交互验算 | [workbench.py](../skills/hardware/scripts/workbench.py) | 静态 HTML 可单独打开。需即时重算或查本机原页时用本地服务，浏览器不会默认打开。 |
| 按既定电路出示意图 | [Schemdraw](../skills/draw-schemdraw-circuit/SKILL.md) | 需相应 Python 绘图依赖。原生原理图按下面的平台选路。 |
| 选型、批查和建库准备 | [component-sourcing](../skills/component-sourcing/SKILL.md) | 本地阻容索引由使用者提供。在线查料另装 [Component Sourcing MCP](https://github.com/zhr1008/component-sourcing-mcp)。批查还需兼容的 MCP Python SDK。选型表从经核对的 JSON 导出。 |
| 建 BOM 档案与采购锁 | [档案工具](../skills/bom-material-archive/references/bom-archive-tool.md)、[资格检查](../skills/qualify-pcba-sourcing/SKILL.md) | XLSX 输入需 openpyxl。核数量价和库存时效时，使用同一渠道、同一变体的可追溯记录。 |
| 做频响、建立或瞬态试验 | [SPICE 量测](../skills/design-and-review-circuit/references/spice-readback.md) | 指定本机 ngspice 和受信网表。需外部宏模型时核型号、引脚和文件哈希。LTspice、Multisim 按项目另配。 |
| 输出制造资料 | [制造专项](../skills/release-pcba-fabrication/SKILL.md) | 核 CSV 和已有清单可离线做。独立读 Gerber 和 Excellon 可选 Gerbonara。 |
| 机械配合与实体验证 | [机械专项](../skills/lab-hardware-cad/SKILL.md) | 夹具可用 build123d。STEP、FreeCAD、SOLIDWORKS 的可用能力按本机 CAD 确认。外发原件或几何需单独许可。 |
| 编译、烧录、采集和联调 | [工具链选择](../skills/embed-ai-tool/SKILL.md)、[步骤预览](../skills/workflow/SKILL.md) | 编译器、SDK、调试器、仪器及驱动按项目配置。流程预览不改变设备，实操另核硬件身份和授权。 |

## 目标 EDA 不同，证据也不同

| 平台 | 保存文件和本地生成 | 需要另行验证 |
| --- | --- | --- |
| Altium Designer | `ad-saved` 和库专项读保存件。`realize --board --altium` 或 `project-ad` 从物理连接和布线生成独立副本。按功能需要兼容的 altium-monkey、olefile、OCP 与已核供应资产。 | 离线图面、几何和库链接无法证明 AD 已原生编译、完成原生 ERC/DRC 或正确显示三维颜色。需要未保存信息时才升级到定向只读桥接。 |
| KiCad | 随包脚本可读已有 ERC/DRC JSON，或生成候选工程。原生重跑需对应 CLI、项目设置和库表。 | 核实际导出的网络、板上焊盘、例外和禁用检查。不能把空报告当作完整覆盖。 |
| EasyEDA Pro | [专业版专项](../skills/easyeda-agent/SKILL.md)要求匹配的编辑器扩展和连接器。 | 确认目标文档和焦点。空数据、断连、写入超时时先回读，避免盲目重试。 |
| Cadence | [结构分析](../skills/schematic-analyzer/SKILL.md)使用受支持的 OrCAD Capture XML 与 Allegro 网表。 | 结构提取范围不包括任意原生数据库的编辑、编译或验证。 |

[AD 适用版本与层叠](../skills/hardware/references/altium-multilayer.md) · [KiCad 原生检查](../skills/pcb-layout-review/references/kicad-native-checks.md) · [写后回读](../skills/hardware/references/saved-design-readback.md) · [权限](../skills/hardware/references/permission-gates.md)

## 外部工具接到哪一步

下面是已有外部流程可采用的文件交接方式。仓库不代装这些系统，也不默认运行项目中的外部脚本。

| 工程需求 | 可选入口与交接证据 |
| --- | --- |
| 重复生成 KiCad 原生检查和制造文件 | 先用 **KiCad CLI 或作业集** 固化输入、规则与输出。项目已经维护 **KiBot** 配置时，可复用其本地或 CI 流程，把同版 ERC/DRC、Gerber 和钻孔文件交给包内读回与制造检查。CLI 产出的原生 JSON 走 `kicad-report-check`。 [KiCad 9 作业集说明](https://www.kicad.org/blog/2025/02/Version-9.0.0-Released/) · [KiBot](https://github.com/INTI-CMNB/KiBot) |
| 独立检查 Gerber、钻孔和装配 | **Gerbonara** 可按已批准的本地路径查看制包副本，使用 `gerbonara meta <archive>` 读层映射和边界，用 `gerbonara render <archive> <output.svg>` 导出初步视图。核对自动识别的层名、实际外形和孔位。需要对照板面与位号时可用 **InteractiveHtmlBom**，只在用户要求装配可视化时生成。CSV 交给 `assembly-check`。实际方向、原点与贴装预览继续由专项复核。 [Gerbonara CLI](https://gerbolyze.gitlab.io/gerbonara/cli.html) · [InteractiveHtmlBom](https://github.com/openscopeproject/InteractiveHtmlBom) |
| 复现固件问题与读取台架结果 | 有已建好的目标模型时，可用 **Renode** 跑可复现的固件测试。Zephyr 项目可用 **Twister** 选目标及运行方式，运行前区分构建、模拟和实际设备。需要组织真实台架序列时按项目选 **OpenHTF**。保留原始日志、配置、镜像摘要和测试类型。具备明确限值的量测归一化为 `bench-check` 的输入。设备操作按台架权限。 [Renode 测试](https://renode.readthedocs.io/en/latest/introduction/testing.html) · [Zephyr Twister](https://docs.zephyrproject.org/latest/develop/twister/index.html) · [OpenHTF](https://github.com/google/openhtf) |

固定 CLI 直接处理符合格式的原始工程证据。外部工具按现有工程配置和当前目标挑选，生成的文件留在指定本地路径。运行前核对其版本、项目脚本、输出与权限。

许可证适用于各工具本身。项目文件、资产、凭据和宿主配置由安装者在自己的环境管理。
