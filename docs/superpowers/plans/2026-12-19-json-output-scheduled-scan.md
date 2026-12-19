# JSON 输出 + 定时扫描模板 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 `scan` 加 `--json` 结构化输出与 `--min-level` 风险过滤，并提供 GitHub Actions 定时扫描模板与 README 说明，搭好提醒闭环地基。

**Architecture:** 等级序常量与过滤/统计纯函数放 `core.py`；JSON 序列化纯函数放 `report.py`（与现有三种报告并列）；`cli.py` 只做参数与分发，退出码判定始终基于全量评估。模板是 `examples/` 下的静态 YAML，README 同步说明，测试锁定模板关键内容防漂移。

**Tech Stack:** Python 3.10+ 标准库（零运行时依赖）、unittest、coverage（门槛 95%）、ruff、mypy。

**Spec:** `docs/superpowers/specs/2026-12-19-json-output-scheduled-scan-design.md`

## Global Constraints

- 零运行时依赖，只用标准库；Python >= 3.10。
- 退出码语义不变：0 成功、1 错误、2 仅 scan 发现 critical；过滤不改变退出码判定。
- JSON `schema_version: 1`，同版本只增字段不删改；`generated_on` 是基准日（`--today` 或真实今天）。
- `summary` 统计全部资源（过滤前）；`resources` 为过滤后按风险排序结果。
- 字符串原样输出，不做 sanitize 转义（JSON 编码负责转义）。
- 不改评分算法/阈值/配置格式；`report` 不加 json 格式。
- 现有 132 个测试全部继续通过；覆盖率 >= 95%（含分支）。
- 错误走 stderr 中文文案；JSON 模式出错时 stdout 无半成品输出。

## Review Focus

- 资源名/备注含引号、换行、控制字符时 JSON 仍可被 `json.loads` 还原为原值（Task 2 测试）。
- `--min-level` 过滤为空时文本与 JSON 两种模式的表现，且退出码仍按全量判定（Task 3 测试）。
- 配置为空（0 个资源）时 `--json` 输出结构化空结果而非文本提示（Task 3 测试）。
- `--json`/`--min-level` 与 `-c`/`--today` 放在子命令前后组合时都生效（Task 3 测试）。
- 模板 YAML 中的 CLI 参数与真实 CLI 一致（`--json`、`--min-level`、secret 名），防文档漂移（Task 4 测试）。

---

### Task 1: core 等级序、过滤与统计纯函数

**Files:**
- Modify: `freebie_radar/core.py`（文件末尾 `assess_all` 之后追加）
- Test: `tests/test_core.py`（新增 `LevelFilterTests`）

**Interfaces:**
- Consumes: 现有 `Assessment`、`assess_all`。
- Produces:
  - `LEVEL_ORDER: tuple[str, ...] = ("ok", "watch", "warning", "critical")`
  - `filter_by_level(items: list[Assessment], min_level: str) -> list[Assessment]` — 保留等级序 >= min_level 的项，顺序不变；min_level 不在 LEVEL_ORDER 时抛 `ValueError`。
  - `level_summary(items: list[Assessment]) -> dict[str, int]` — 返回 `{"total": N, "critical": a, "warning": b, "watch": c, "ok": d}`，键序固定如上。

- [ ] **Step 1: 写失败测试**

在 `tests/test_core.py` 末尾追加（import 补 `LEVEL_ORDER, filter_by_level, level_summary`）：

```python
class LevelFilterTests(unittest.TestCase):
    def _items(self):
        today = date(2026, 12, 19)
        resources = [
            Resource(name="ok-one"),
            Resource(name="watch-one", expires_on=date(2027, 2, 1)),
            Resource(name="crit-one", expires_on=date(2026, 12, 18)),
        ]
        return assess_all(resources, today)

    def test_level_order(self):
        self.assertEqual(LEVEL_ORDER, ("ok", "watch", "warning", "critical"))

    def test_filter_keeps_at_or_above(self):
        names = [i.resource.name for i in filter_by_level(self._items(), "watch")]
        self.assertEqual(names, ["crit-one", "watch-one"])

    def test_filter_ok_keeps_all(self):
        self.assertEqual(len(filter_by_level(self._items(), "ok")), 3)

    def test_filter_rejects_unknown_level(self):
        with self.assertRaises(ValueError):
            filter_by_level(self._items(), "urgent")

    def test_summary_counts_all(self):
        self.assertEqual(
            level_summary(self._items()),
            {"total": 3, "critical": 1, "warning": 0, "watch": 1, "ok": 1},
        )

    def test_summary_empty(self):
        self.assertEqual(
            level_summary([]),
            {"total": 0, "critical": 0, "warning": 0, "watch": 0, "ok": 0},
        )
```

注意：先核对 watch-one 的分数确实落 watch（2027-02-01 距 2026-12-19 为 44 天，+30 分，watch）；crit-one 已过期 +100，critical。

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m unittest tests.test_core.LevelFilterTests -v`
Expected: FAIL（ImportError: cannot import name 'LEVEL_ORDER'）

- [ ] **Step 3: 实现**

在 `core.py` 末尾追加三个定义，签名与语义如 Interfaces。`filter_by_level` 用 `LEVEL_ORDER.index` 比较；未知等级抛 `ValueError(f"未知风险等级：{min_level}")`。`level_summary` 先建全零 dict 再计数，未知 level 不计入分档但计入 total（防御性，正常路径不会出现）。

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m unittest tests.test_core -v`
Expected: PASS（原有用例 + 新增 6 个）

- [ ] **Step 5: Commit**

```bash
git add freebie_radar/core.py tests/test_core.py
git commit -m "feat(core): 等级序、按等级过滤与全量统计纯函数"
```

---

### Task 2: report.json_report 序列化

**Files:**
- Modify: `freebie_radar/report.py`
- Test: `tests/test_report.py`（新增 `JsonReportTests`）

**Interfaces:**
- Consumes: Task 1 的 `level_summary` 输出 dict；现有 `Assessment`。
- Produces:
  - `json_report(items: list[Assessment], today: date, summary: dict[str, int]) -> str`
    返回 `json.dumps(payload, ensure_ascii=False, indent=2) + "\n"`；
    payload 结构与字段见 spec「JSON 结构」一节，逐字段照抄。
    `next_deadline`：`item.next_deadline is None` 时为 `None`，否则
    `{"date": iso, "kind": item.next_deadline_kind, "days_left": item.days_left}`。
    `idle_deadline` 为 `item.resource.effective_idle_deadline` 的 iso 或 None。
    `raw_score` 为 `item.raw_score if item.raw_score is not None else item.score`。
    `reasons` 为 `list(item.reasons)`。

- [ ] **Step 1: 写失败测试**

`tests/test_report.py` 追加（import 补 `json`、`json_report`、`level_summary`、`assess_all` 按现有 import 风格）：

```python
class JsonReportTests(unittest.TestCase):
    def _payload(self, resources, today=date(2026, 12, 19)):
        items = assess_all(resources, today)
        return json.loads(json_report(items, today, level_summary(items)))

    def test_structure_and_fields(self):
        payload = self._payload([
            Resource(name="Storage", category="storage", quota="1 TB",
                     used_percent=82, idle_deadline=date(2027, 3, 2),
                     idle_after_days=90, last_used_on=date(2026, 12, 1),
                     url="https://example.com/storage", notes="备注")
        ])
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["generated_on"], "2026-12-19")
        self.assertEqual(payload["summary"],
                         {"total": 1, "critical": 0, "warning": 0,
                          "watch": 1, "ok": 0})
        (item,) = payload["resources"]
        self.assertEqual(item["name"], "Storage")
        self.assertEqual(item["used_percent"], 82.0)
        self.assertEqual(item["level"], "watch")
        self.assertEqual(item["next_deadline"],
                         {"date": "2027-03-01", "kind": "idle", "days_left": 72})
        self.assertEqual(item["idle_deadline"], "2027-03-01")
        self.assertIsNone(item["expires_on"])
        self.assertEqual(item["last_used_on"], "2026-12-01")

    def test_no_deadline_is_null(self):
        payload = self._payload([Resource(name="Plain")])
        self.assertIsNone(payload["resources"][0]["next_deadline"])

    def test_expired_days_left_negative(self):
        payload = self._payload(
            [Resource(name="Old", expires_on=date(2026, 12, 16))])
        deadline = payload["resources"][0]["next_deadline"]
        self.assertEqual(deadline, {"date": "2026-12-16",
                                    "kind": "expires", "days_left": -3})

    def test_empty_resources(self):
        payload = self._payload([])
        self.assertEqual(payload["resources"], [])
        self.assertEqual(payload["summary"]["total"], 0)

    def test_special_chars_round_trip(self):
        name = '引"号\n换行\x1b[31m'
        payload = self._payload([Resource(name=name, notes="a\tb")])
        self.assertEqual(payload["resources"][0]["name"], name)
        self.assertEqual(payload["resources"][0]["notes"], "a\tb")
```

核对 watch 分数：idle 有效日 2027-03-01 距 2026-12-19 为 72 天 +12，额度 82% +28，闲置 18 天不加分，共 40，watch。✓

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m unittest tests.test_report.JsonReportTests -v`
Expected: FAIL（ImportError: cannot import name 'json_report'）

- [ ] **Step 3: 实现**

`report.py` 顶部 import 补 `json`；文件末尾加 `json_report`，字段逐项按 Interfaces 与 spec。日期转 iso 用小 helper `_iso(d: date | None) -> str | None`。

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m unittest tests.test_report -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add freebie_radar/report.py tests/test_report.py
git commit -m "feat(report): json_report 结构化输出（schema_version 1）"
```

---

### Task 3: CLI scan --json / --min-level

**Files:**
- Modify: `freebie_radar/cli.py`
- Test: `tests/test_cli.py`（新增 `ScanJsonAndFilterTests`）

**Interfaces:**
- Consumes: Task 1 `LEVEL_ORDER/filter_by_level/level_summary`，Task 2 `json_report`。
- Produces: `scan` 子命令新参数 `--json`（store_true）、`--min-level`（choices=LEVEL_ORDER，默认 "ok"）；行为见 spec「CLI」一节。

实现要点（cli.py）：
- `build_parser` 中 scan 加两个参数；help 文案中文。
- `main` 的 scan 分支：`assessed = assess_all(...)` 后
  `summary = level_summary(assessed)`，
  `shown = filter_by_level(assessed, args.min_level)`；
  `--json` 时 `print(json_report(shown, today, summary), end="")`；
  文本模式：`shown` 非空走 `terminal_report(shown)`；`shown` 空但
  `assessed` 非空时打印 `没有达到 {min_level} 及以上风险的资源。`；
  `assessed` 空保持现有 terminal_report 空提示。
- 退出码：`2 if any(item.level == "critical" for item in assessed) else 0`（全量判定，不变）。
- 注意现有代码 scan/report 共用 `assessed` 计算段，改动只动 scan 分支，不影响 report。

- [ ] **Step 1: 写失败测试**

`tests/test_cli.py` 追加，复用 `CliTestBase.run_cli`（先读其实现确认返回约定：stdout/stderr/退出码如何取）。用例清单（每条一个 test 方法）：
1. `scan --json` 输出可 json.loads，schema_version=1，summary 与资源数正确，退出码 0。
2. 有 critical 时 `scan --json` 退出码 2 且 stdout 仍是合法 JSON。
3. `--min-level warning` 文本模式只剩 warning+ 资源名，ok 资源名不出现。
4. `--min-level critical` 且无 critical：退出码 0，文本含「没有达到 critical」；JSON 模式 resources=[] 且 summary.total 为全量。
5. `--min-level` 非法值：退出码 1，stderr 中文报错。
6. 空配置 `scan --json`：resources=[]、summary.total=0、退出码 0。
7. 配置损坏时 `scan --json`：退出码 1，stdout 为空。
8. `-c cfg --today D scan --json --min-level watch` 与参数全放子命令后两种写法结果一致。
9. `--json` 与 `--today` 组合：generated_on 等于 --today 值。

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m unittest tests.test_cli.ScanJsonAndFilterTests -v`
Expected: FAIL（unrecognized arguments: --json）

- [ ] **Step 3: 实现**

按上面实现要点改 cli.py；import 补 `filter_by_level, level_summary, LEVEL_ORDER`（core）与 `json_report`（report）。

- [ ] **Step 4: 跑测试确认通过 + 全套**

Run: `python3 -m unittest discover -s tests`
Expected: PASS，全部用例（含原 132 个）

- [ ] **Step 5: Commit**

```bash
git add freebie_radar/cli.py tests/test_cli.py
git commit -m "feat(cli): scan --json 与 --min-level 风险过滤"
```

---

### Task 4: 定时扫描模板 + README

**Files:**
- Create: `examples/scheduled-scan.yml`
- Modify: `README.md`
- Test: `tests/test_cli.py` 或新文件 `tests/test_examples.py`（模板内容断言）

**Interfaces:**
- Consumes: Task 3 的 CLI 参数（`--json`、`--min-level`）。
- Produces: 可复制的 Actions 模板；README「定时扫描与提醒」小节。

模板内容要点（spec「定时扫描模板」一节逐条落实）：
- 头部中文注释：复制到自己仓库 `.github/workflows/freebie-radar.yml`；
  配置放 secret `FREEBIES_JSON`（私有仓库也可直接提交 freebies.json，
  二选一注释说明）；有 critical 时 job 失败触发 GitHub 通知邮件。
- `on: schedule: - cron: "0 1 * * *"`（UTC 01:00 = 北京时间 09:00，注释标明）
  + `workflow_dispatch`。
- `permissions: contents: read`。
- steps：checkout → setup-python 3.12 → `pip install git+https://github.com/ZDirectx-dev/freebie-radar.git`
  （注释：发布 PyPI 后可换 `pip install freebie-radar`）→
  secret 写 `freebies.json`（`printf '%s' "$FREEBIES_JSON" > freebies.json`，env 注入，不回显）→
  `freebie-radar scan --json --min-level warning | tee scan.json`
  （注意管道会吞退出码：用 `set -o pipefail` 或先跑存文件再 cat，
  保证 critical 时 step 失败）→ upload-artifact 存 scan.json（`if: always()`）。

README 改动：
- 命令一览表 scan 行补 `--json`/`--min-level`；新增「定时扫描与提醒」
  小节：模板用法三步、secret 配置、退出码报警原理、本地 cron 示例
  （`0 9 * * * cd ~/freebie-radar && python3 -m freebie_radar scan --min-level warning || echo ...`，
  说明退出码 2 触发）、JSON 字段简表、Actions schedule 延迟/停用提醒。
- 路线图勾掉「GitHub Actions 定时扫描模板」。
- 开发小节测试数量更新为实际新总数（跑完后填）。

- [ ] **Step 1: 写失败测试**

`tests/test_examples.py`：读 `examples/scheduled-scan.yml`，断言包含
`FREEBIES_JSON`、`--json`、`--min-level`、`schedule`、`workflow_dispatch`、
`contents: read`；断言 README 包含「定时扫描与提醒」与 `scheduled-scan.yml`。

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m unittest tests.test_examples -v`
Expected: FAIL（文件不存在）

- [ ] **Step 3: 写模板与 README**

按上面要点创建/修改。

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m unittest discover -s tests`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add examples/scheduled-scan.yml README.md tests/test_examples.py
git commit -m "docs: GitHub Actions 定时扫描模板与提醒说明"
```

---

### Task 5: 全量验证与收尾

**Files:**
- Modify: 视验证结果（版本号 `pyproject.toml` 与 `freebie_radar/__init__.py` 升 0.3.0，如项目惯例为功能升 minor；先看 git log 版本递增规律再定）

- [ ] **Step 1: 全套检查**

```bash
python3 -m unittest discover -s tests -v
coverage run -m unittest discover -s tests && coverage report --fail-under=95
ruff check .
mypy freebie_radar
```

Expected: 全绿；覆盖率 >= 95%。工具缺失时在 venv 中 `pip install -e ".[dev]"` 后重跑，不跳过。

- [ ] **Step 2: 冒烟**

```bash
python3 -m freebie_radar -c examples/freebies.example.json scan --today 2026-12-16 --json
python3 -m freebie_radar -c examples/freebies.example.json scan --today 2026-12-16 --min-level warning
python3 -m freebie_radar -c examples/freebies.example.json scan --today 2026-12-16; echo exit=$?
```

Expected: JSON 合法且与 spec 示例字段一致；过滤后只剩 watch 资源；退出码 0。

- [ ] **Step 3: 版本与提交**

按项目版本惯例升版（如适用），commit；设计文档状态改「已实现」随同提交。

- [ ] **Step 4: 汇报**

向用户汇报：新命令用法、模板位置、测试/覆盖率结果；说明未推送远程，
等用户决定 push/PR。
