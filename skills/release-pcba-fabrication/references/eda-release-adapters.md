# EDA release adapters

Use the authoritative EDA's native output job or CLI. Record tool/version,
source revision, origin, units, side/rotation convention, layer mapping, and
every command or job configuration needed to reproduce the release.

- **KiCad:** native Gerber/drill/position/BOM/STEP/PDF exports; pair board and
  project files because rules and stackup may live outside the board.
- **Altium:** controlled OutputJob for Gerber/ODB++/IPC-2581, NC drill, BOM,
  pick-and-place, assembly drawing, and 3D evidence.
- **EasyEDA Standard/Pro:** use the matching edition's fabrication and assembly
  export; verify origins and rotations independently.
- **EAGLE/Fusion:** use CAM processor/manufacturing outputs plus native BOM/CPL;
  preserve the exact CAM configuration.
- **ODB++/IPC-2581:** may replace several loose files when the manufacturer
  accepts them, but still include BOM/assembly and a manifest of the delivered
  package.

For Gerber/Excellon output, a separately installed [Gerbonara CLI](https://gerbolyze.gitlab.io/gerbonara/cli.html)
can read layer metadata and generate an independent local view. Verify the
inferred layer mapping against the export log before using it as evidence.
Run the [BOM/CPL check](assembly-check.md) against the same assembly variant.

## Altium 装配图和 OutJob 回读

单独交付贴片图时，按请求生成和核对 PDF 即可。正式制造冻结另按放行清单核同版 CAM、BOM/CPL 和签核证据。导出前冻结工程、PCB、OutJob 和具名装配变体，核对容器、输出目录及覆盖行为。存在多板或多工程时，逐块绑定，不依赖当前活动文档或第一个 OutJob。

原理图曾重编号时，按变体的稳定组件身份核到当前位号，逐项对照应贴、DNP、手焊和替代件。发现旧位号与当前身份冲突，先回源修正，再核对明确选中变体的 OutJob。用户要求局部视图、标注或隐藏边框时，可在单独的出图配置或副本做版面调整，保留生产边界。若请求底视图，用目标读者的翻板约定明确镜像方向，并回读一个非对称定位特征；无底面装配件时，清楚记录空装配面。保存并检查实际 PDF 的页、板号、变体、面别及必要的位号／DNP 提示。只看 OutJob 的成功提示无法覆盖这些检查。

## 制造角色与实体边界

机械层可同时含板框、内铣、器件框和装配标记。按实际 CAM 工件点验外框与内孔／槽的轮廓、闭合关系和镀铜属性，排除非制造对象。`check_cam.py` 的边界和计数证据应与独立 CAM 轮廓检查一起使用。按 [装配检查](assembly-check.md) 确认同变体的实际布件面，核制造 paste 层的真实开口，并区分 SMT、通孔与手焊。装配 PDF 可以交付空面；是否购买外发钢网由后续采购按实际工艺决定。

If only derived fabrication files exist, audit and package them but mark native
source traceability BLOCKED or USER_REVIEW. Never reconstruct a release revision
from filenames alone.

已有 KiBot 产物可以按实际角色提交给原有清单构建器。保留输出配置、源摘要、版本与变体，以及 Gerber、钻孔、BOM/CPL 的独立读回。DRC 使用同源且现有检查器支持的原生报告。旧文本日志或 preflight 成功提示作为旁证，原理图一致性与规则覆盖另行核实。 [KiBot DRC](https://kibot.readthedocs.io/en/latest/configuration/preflights/drc.html)
