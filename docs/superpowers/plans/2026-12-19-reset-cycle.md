# 周期重置额度 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给资源加每 N 天滚动重置周期（锚点推算下次重置日），浪费风险计分，四种报告展示，add 命令支持新参数。

**Architecture:** `Resource` 加两字段与 `next_reset_on(today)` 纯推算；`Assessment` 带 `next_reset_on/reset_days_left`；`assess` 加浪费分段；report/cli 只做展示与参数。旧配置兼容，退出码语义不变。

**Tech Stack:** Python 3.10+ 标准库、unittest、coverage 95%、ruff、mypy。

**Spec:** `docs/superpowers/specs/2026-12-19-reset-cycle-design.md`

## Global Constraints

- 零运行时依赖；旧配置（无新字段）行为不变；现有 156 测试全过。
- 两字段成对校验；`reset_every_days` 1–36500 正整数。
- 重置日当天 days_left = 周期天数（刚刷新），不为 0。
- 浪费分：≤3天&用量<50% +45；≤7天&用量<50% +30；≤14天&用量<30% +18；用量未知不计分（≤14天加提示原因）；用量≥50% 不加分。
- JSON schema_version 1 内增 `next_reset` 字段。
- 版本保持 0.3.0（同分支未发布，不再升版）。

## Review Focus

- 锚点在未来、周期整除、闰年、N=1、日期溢出的推算边界（Task 1）。
- 计分临界值 3/7/14 天与用量 30/50%（Task 2）。
- 只给一个重置字段时配置与 CLI 都报错（Task 1/4）。
- 无重置资源四种报告不出现重置行/列内容污染（Task 3）。

---

### Task 1: core 字段、校验与推算

**Files:** Modify `freebie_radar/core.py`；Test `tests/test_core.py`（`ResetCycleTests`）

**Interfaces:**
- `Resource.reset_every_days: int | None = None`
- `Resource.reset_anchor_on: date | None = None`
- `Resource.next_reset_on(today: date) -> date | None`（规则见 spec）
- `from_dict`/`to_dict` 含两字段；成对校验；溢出在加载时暴露。

- [ ] 写失败测试：推算（锚点今天→+N、昨天、未来、整除、闰年、N=1）、成对校验、非法类型/范围、to_dict 往返、溢出报错。
- [ ] 跑测试确认失败。
- [ ] 实现：`_KNOWN_FIELDS` 加两字段；校验仿 `idle_after_days`；推算用整除公式，OverflowError 转 ValueError 中文文案。
- [ ] 跑 `tests.test_core` 通过，commit。

### Task 2: assess 浪费计分

**Files:** Modify `freebie_radar/core.py`；Test `tests/test_core.py`

**Interfaces:**
- `Assessment.next_reset_on: date | None = None`
- `Assessment.reset_days_left: int | None = None`
- `assess` 填两字段并按 spec 表加浪费分与原因文案：
  `N 天后重置，还剩 X% 没用（清零）`（X = 100-used，整数格式化同现有 %g 风格）；
  用量未知且 ≤14 天：`每 N 天重置，下次 YYYY-MM-DD；未记录用量`。

- [ ] 写失败测试：三档计分与临界、用��未知、用量≥50、叠加截断 raw_score、无重置时两字段 None。
- [ ] 跑测试确认失败。
- [ ] 实现计分段（放在闲置段之后、reasons 兜底之前）。
- [ ] 跑 `tests.test_core` 通过，commit。

### Task 3: 报告展示与 JSON

**Files:** Modify `freebie_radar/report.py`、`freebie_radar/cli.py`（list 行）；Test `tests/test_report.py`、`tests/test_cli.py`

**Interfaces:**
- 终端：`下次重置：YYYY-MM-DD（N 天后，每 M 天）` 一行（有重置时）。
- Markdown：新增「下次重置」列，值 `YYYY-MM-DD（N 天后）` 或 `-`。
- HTML：`<p class="deadline">下次重置：…</p>` 同终端文案。
- JSON：`next_reset: {"date","days_left","every_days"} | null`。
- list：行尾附 `下次重置 YYYY-MM-DD`（有重置时）。

- [ ] 写失败测试：四种输出含重置/不含重置、JSON 结构与 null、list 行。
- [ ] 跑测试确认失败。
- [ ] 实现（report 加 `reset_text(item)` helper 复用文案）。
- [ ] 跑全套通过，commit。

### Task 4: CLI add 参数与 README

**Files:** Modify `freebie_radar/cli.py`、`README.md`；Test `tests/test_cli.py`

- `add --reset-every-days N --reset-anchor-on YYYY-MM-DD`，走 from_dict 校验。
- README：字段表加两行、add 参数说明、风险等级小节加浪费计分表、
  锚点校准与旧版本兼容注记、测试数量更新。
- 示例配置给 Example AI Credits 加重置字段并同步 README 示例输出
  （先算清分数变化再改，确保示例与实跑一致）。

- [ ] 写失败测试：add 带参数落盘、只给一个退出码 1。
- [ ] 跑测试确认失败。
- [ ] 实现 + README。
- [ ] 跑全套通过，commit。

### Task 5: 全量验证与审查

- [ ] unittest 全套、coverage ≥95%、ruff、mypy、示例冒烟（scan/json/report）。
- [ ] 独立审查子代理看整分支新增 diff，修 Critical/Important。
- [ ] 汇报；不推送（用户已定先留本地）。
