---
name: altium-library
description: >-
  Create, reuse and verify Altium schematic symbols (.SchLib), PCB footprints (.PcbLib), embedded STEP and symbol-to-footprint links from drawings or existing libraries. Includes related footprint variants and fully mated connectors. 适用于按图纸建库、核对焊盘与脚号、复用现有符号、扩展封装系列及核验 3D 装配。
---

# Altium 라이브러리 제작·검증

[行为综合的工程副本](../hardware/references/port-synthesis.md)按实体芯片共享一套分件库及封装。每个单元和电源单元都要核物理脚号与所属分件，NC、中文、PartId、UID、焊盘旋向和模型另做保存态回读。

生成可编辑项目时，走[独立 AD 工程](../hardware/references/altium-multilayer.md)。不要只交库。核对库和实例的参数双表示、焊盘、真实模型与 UID，把试验副本与正式工程写入分开。

从已冻结设计包建试验库用 [project-library](../hardware/references/design-realization.md) 或已验证的专项流程。只新建独立目录。重新核同一 C 号的型号、真实针号、原厂焊盘图、立创模型、颜色和中文双表示，后续原生放置与合库另走门禁。不可将试验库当成用户共享库的直接替换件。

正式替换先据 [工程决策](../hardware/references/design-workflow.md) 的影响面核实际脚位、焊盘、热和装配。交精确 MPN、库件哈希与厂家原页，既有只读和原库写入门禁适用。

## 本机 Codex 路由：磁盘文件优先

凡是已有的 `.SchLib` / `.PcbLib` 文件，默认使用 `altium-offline-library` 的 `read_schlib`、`read_pcblib`、`validate_library`、`diff_libraries`、`render_symbol` / `render_footprint`。写库用用户指定的副本，写后重新读取。详见同级 [component-sourcing](../component-sourcing/SKILL.md) 的离线路径。

替换已有正式 SchDoc、SchLib、PcbLib 或 IntLib 时，按[候选副本门禁](references/library-update-guard.md#候选副本门禁)冻结原件及预期，写入 `prepare` 回执指定的候选，由 `release` 校验、替换及回读。需要前台、库注册或正式路径写入时，按当前授权执行。

常规库操作按交付范围选择保存态核验和原生验收。整板 3D 外观和组件放入接线图后的版式需要对应原生消费端证据。使用能导入实际所需模块的 [Python 环境](references/altium-monkey-api.md#인터프리터)。仅需读库时可复用兼容的 `components` 环境。联合 STEP 几何核验时还须能导入 `OCP`。

## 建库顺序

Windows 上替换一个已有共享库前，遇到占用可用 `scripts/when_replaceable.py <目标库> --wait-seconds 30 --run <已授权的发布命令及参数>`。等待期间只探测可替换性，超时返回 75 且不启动发布；条件满足后只启动一次并传回子进程退出码。发布程序仍负责校验源与目标、处理临时抢锁和回滚。核对 STEP 外形尺寸可直接运行 `scripts/measure_step_bounds.py <模型.step>`，返回最小点、最大点和毫米尺寸。

1. 用完整订购型号、封装图号、原厂 pin 表和建议焊盘图确定目标。用 `scripts/survey_library.py` 盘点保存库，选基准件做逐脚对照。绘制或改画前按 [原理图风格与验收](../hardware/references/schematic-style.md) 选项目约定或同类样本。
2. 用 `scripts/measure_drawing.py` 取矢量尺寸，确定焊盘、孔、裸焊盘、Pin 1、视向和单位。矩形多脚符号可用 `scripts/fit_symbol_body.py` 检查引脚和图形。
3. 在指定副本写入，用 `scripts/diff_symbol.py`、离线重读和渲染比对引脚与焊盘映射、电气类型、尺寸、可连接性及模型方向。项目库要求所有引脚为 `Passive` 时，覆盖全部分部、隐藏脚和显示模式并逐脚读回。
4. 从保存后的候选库执行 [封装放行核对](references/footprint-release-check.md)，逐脚核对电气映射与几何、板面、方向和装配。合并或更新已有库还要按 [库更新守门与中文回读](references/library-update-guard.md) 核存储键、MPN、描述、参数和未修改条目。同步已放置实例时，从保存工程回读图形、针脚热点、现有网络、位号、封装关联及 Unique ID。

需要 3D 且有准确立创 C 号时，先独立下载 STEP，再核对型号、轮廓、落脚和姿态。符号或封装转换状态不能代替 STEP 下载结果。线对板板座用[配对件与接线交付](references/series-and-mating.md)补齐胶壳和满配端子，库件字段只写可复用信息。

写入中文和特殊字符时，用可信预期同时核 Unicode、兼容字段、索引及实际展示。整页重写还要核未改实例的引脚名及说明。IntLib 候选和正式版均按[集成库与整页回归](references/library-update-guard.md#集成库和整页回归)检查实际内嵌源库、在用封装及正反向样本。

完整制作步骤、STEP 附着和验收见 [建库操作参考](references/library-construction.md)。手动标题在接线图中的位置按[组件放置读回](references/library-construction.md#接线图库文字定位)验收。

新建或换模先用 `--inspect-step` 对照来源与派生件，再用 `--min-step-colors` 验保存库嵌件。遇到白模先定位用户打开的文件版本和位号，逐层核颜色丢失的位置；承诺交付整板显示或整板导出时按[颜色与实际显示验收](references/series-and-mating.md#step-颜色与实际显示验收)核各自消费端。装配几何另取模型及尺寸证据。

扩展系列、批量复用符号或交付插合 3D 时，读 [系列封装与配对件装配](references/series-and-mating.md)。同号映射运行 `scripts/check_pin_pad_links.py`。一脚多焊盘保留物理编号，先冻结独立针表，再用同一入口的 [--pin-map](references/series-and-mating.md#显式引脚与焊盘映射) 读回映射所属模型、实际脚号和全部编号焊盘。
