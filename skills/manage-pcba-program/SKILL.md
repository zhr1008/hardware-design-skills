---
name: manage-pcba-program
description: Coordinate an evidence-gated electronic product and PCBA workflow from an idea, circuit description, schematic, netlist, PCB, BOM, or fabrication package through a reviewed order. Use for end-to-end requests, multi-stage hardware projects, workflow recovery, gate tracking, change invalidation, or deciding which specialist skill is required next.
---

# PCBA Program Manager

开放任务沿用[工程工作态](../hardware/references/engineering-work.md)的同版输入，已有派发包不重复启动。仅登记同版工件和审批。示例、单点复核、工作台导出及候选物料均不能直接改变阶段状态。

直接任务走现有专项。开放式任务沿用工作态台账，正式交接才按[系统契约和一页协议](../hardware/references/system-contract.md)固定共享事实。正式阶段消费已验收的 case、快照和 impact。关项前核身份、变体、证据与批准；发现反例只失效相关阶段，退回负责的工程决定。

工程决定由 [硬件工程流程](../hardware/references/design-workflow.md) 形成。新正式项目可用 `program_state.py init --formal-engineering`；工程阶段通过需 `set-stage --engineering-case` 重新核验。制造阶段再绑定当前 manifest 和 CPL。授权时用 `invalidate-impact --case … --change-file … --reason …` 消费当前版、当前变体的影响结果。旧项目状态仍可读并沿用原合同。状态记录与真实项目签核、现场/采购授权分别管理。

Coordinate specialists; do not replace them. Default shared artifacts to
`.pcba-workflow/` and use only `PASS`, `BLOCKED`, or `USER_REVIEW` for gate
status.

For complete hardware/firmware products, `hardware-solution` owns system contracts,
reference reuse, firmware and physical verification; this manager owns the PCBA
stage record. Avoid calling the top-level orchestrator recursively from each stage.
Focused requests may use any specialist directly without initializing this manager.
Reuse existing task authorization; a stage transition is not a new permission prompt.

## Start

1. Read repository instructions and inventory available descriptions, native
   EDA sources, generators, netlists, renders, PCB files, BOM/CPL files,
   manufacturing packages, test evidence, and approvals.
2. Read [references/stage-gates.md](references/stage-gates.md).
3. Identify the actual specialist and execution tools. If a named skill is absent,
   use an available equivalent or ordinary tooling when it can produce the same
   evidence. Block only the dependent operation whose engineering evidence or
   authorization is genuinely missing; never improvise an approval.
4. Initialize or validate `.pcba-workflow/program-state.json` with
   `scripts/program_state.py`. Its `scope: program_state` result reports the
   state file's validity. Read individual `stages` entries for gate status.
5. When the user requests a timelapse, tutorial, case study, or recorded demo,
   read [references/recorded-workflow.md](references/recorded-workflow.md) and
   initialize the hash-chained event log before the first design action.

## Route the work

- Description or incomplete requirements: `$plan-electronic-product`.
- BOM, MPN, stock, package, CAD, lifecycle, or substitution: `$qualify-pcba-sourcing`.
- Electrical architecture, ratings, power, reset, timing, safe state, or circuit
  correctness: `$design-and-review-circuit`.
- Label-heavy, visually floating, overlapping, or netlist-like schematic:
  `$schematic-humanizer` after capturing a connectivity baseline.
- Placement, routing, layers, planes, DRC, SI/PI, RF, or DFM:
  `$pcb-layout-review`.
- Gerber, drill, BOM, CPL, render, and revision-consistent release:
  `$release-pcba-fabrication`.
- Live JLCPCB quote, matching, preview, price, cart, or order:
  `$operate-jlcpcb-order`.

Run the humanizer early when presentation blocks review, but never use its
readability result as circuit approval. Require sourcing and circuit gates
before placement freeze.

## Manage evidence and change

- Record every artifact path, revision, SHA-256, gate status, unresolved risk,
  and approval evidence in program state.
- Invalidate downstream gates after controlled data changes. Use
  `scripts/program_state.py invalidate --change ...`; do not manually preserve
  a stale PASS.
- At manufacturing PASS, set the stage with `--release-manifest` and nonempty
  `--evidence`. After a supplier-side placement correction, use the
  [browser edit recovery procedure](references/stage-gates.md#browser-placement-recovery).
- Keep substitution, assembly-placement, final-price, and payment approvals
  separate. Approval at one gate never implies another.
- Respect user intent: review-only requests do not authorize design edits,
  browser mutations, cart changes, or payments.
- In recorded mode, append events only after saved, inspectable checkpoints.
  Keep promotion-safe frames separate from private evidence, record authentic
  failures and corrections without staging fake defects, and validate hashes
  after every stage. Let the recorder snapshot mutable inputs and outputs;
  never edit generated sequence-scoped checkpoint copies.
- Stop on contradictory revisions, missing source-of-truth data, unverifiable
  safety assumptions, or a specialist BLOCKED result.

## Finish

Report current gate, completed evidence, invalidated work, unresolved risks,
required user reviews, and the next specialist. A program is complete only
when the requested terminal gate is PASS and no required work remains.
For a pre-order demo, finish at `order_stop: USER_REVIEW`, validate and close
the recording, and do not cross its declared `stop_before` boundary.
