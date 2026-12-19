# 设计：JSON 输出 + 定时扫描模板（提醒闭环地基）

日期：2026-12-19
状态：已实现（v0.3.0）

## 意图与为什么

Freebie Radar 的使命是「别让免费额度悄悄过期」，但现在只有用户主动运行
`scan` 才会知道风险。提醒闭环缺两块地基：

1. 机器可读的扫描结果，供 cron / GitHub Actions / 其他脚本消费；
2. 一个可直接抄用的定时扫描模板，让「定时跑 + 有紧急就报警」开箱可用。

本次只做地基，不做通知渠道本身（Telegram / 企业微信 / 邮件留待下一轮，
届时消费本次的 JSON 输出）。

## 目标

- `scan --json` 输出结构化 JSON，字段稳定、带 schema 版本号。
- `scan --min-level <level>` 按风险等级过滤输出（文本与 JSON 模式都生效）。
- 退出码语义不变：`0` 成功、`1` 错误、`2` 仅 scan 发现 critical。
  过滤不改变退出码判定（判定基于全部资源，不基于过滤后结果）。
- 提供 GitHub Actions 定时扫描模板与 cron 示例，写入 README。
- 保持零运行时依赖；现有 132 个测试全部继续通过；覆盖率门槛 95% 不降。

## 非目标

- 不做 `notify` 命令，不内置任何通知渠道，不引入密钥配置。
- 不改风险评分算法、阈值与等级划分。
- 不改配置格式（不加新字段）。
- `report` 命令本次不加 json 格式（JSON 入口只在 `scan`，避免两个入口
  语义漂移；将来如需再议）。

## 方案对比

- **A. 只加 `report --format json` + 模板**：改动最小，但 `report` 退出码
  恒为 0，定时任务无法靠失败报警，下游还要自己判断紧急程度。
- **B. `scan --json` + `--min-level` 过滤 + 模板（已选）**：复用 scan
  既有的退出码语义，过滤让模板和脚本只关心值得提醒的资源，JSON 带
  `schema_version` 保证下游稳定。改动适中。
- **C. 直接做 `notify` 通知命令**：闭环最完整，但要处理 webhook/token
  等敏感配置，与「配置不放密钥」的现有定位冲突，体积大。推迟到 JSON
  地基稳定之后单独设计。

## 设计细节

### CLI

```
freebie-radar scan [--json] [--min-level {ok,watch,warning,critical}]
```

- `--json`：输出 JSON 到 stdout（UTF-8，`ensure_ascii=False`，缩进 2）。
- `--min-level`：只输出等级不低于该值的资源。等级序
  `ok < watch < warning < critical`。默认不过滤（等价于 `ok`）。
- 两者可组合；`--min-level` 对文本输出同样生效。
- `-c/--config`、`--today` 的位置规则与现有 scan 一致（子命令前后均可）。
- 过滤后为空时：JSON 模式输出空 `resources` 数组；文本模式输出一行
  提示（如「没有达到 warning 及以上风险的资源。」），不输出空报告头。
  配置本身为空时保持现有行为（JSON 模式同样输出结构化空结果）。
- 退出码：只要全部资源中有 critical 即为 2，与 `--json`、`--min-level`
  无关；错误仍为 1，错误信息走 stderr，JSON 模式下 stdout 不输出
  半成品 JSON。

### JSON 结构（schema_version: 1）

```json
{
  "schema_version": 1,
  "generated_on": "2026-12-19",
  "summary": {
    "total": 3,
    "critical": 0,
    "warning": 0,
    "watch": 2,
    "ok": 1
  },
  "resources": [
    {
      "name": "Example Storage",
      "category": "storage",
      "quota": "1 TB",
      "used_percent": 82.0,
      "score": 40,
      "raw_score": 40,
      "level": "watch",
      "reasons": ["72 天后闲置删除（2027-03-01）", "额度已用 82%"],
      "next_deadline": {
        "date": "2027-03-01",
        "kind": "idle",
        "days_left": 72
      },
      "expires_on": null,
      "idle_deadline": "2027-03-01",
      "last_used_on": "2026-12-01",
      "url": "https://example.com/storage",
      "notes": "限时空间和永久空间最好分开记录"
    }
  ]
}
```

约定：

- `generated_on` 是基准日（`--today` 或真实今天），不是生成时刻，
  保证 `--today` 下输出完全确定、可复现。
- `summary` 统计的是**全部**资源（过滤前），`resources` 是过滤后
  按风险排序的结果（排序规则与现有 scan 一致）。
- `next_deadline` 无期限时为 `null`；`kind` 取值 `expires` / `idle`，
  与 core 内部一致；`days_left` 可为负（已过）。
- `idle_deadline` 输出**有效**闲置删除日（固定日与
  `last_used_on + idle_after_days` 取较早者），与报告口径一致；
  原始字段 `idle_after_days` 不单独输出（下游需要时再加，属兼容扩展）。
- 字符串原样输出，不做 `sanitize_inline` 转义：JSON 编码本身已转义
  控制字符，消费方拿到的是真实值。URL 只输出配置中已通过校验的值
  （加载时已拒绝不安全 URL），无额外处理。
- 兼容性承诺：`schema_version` 内只增字段不删改；破坏性变更升版本。

### 代码落点

- `freebie_radar/report.py`：新增 `json_report(items, today, summary)` 
  或等价纯函数，输入已评估、已过滤的 `Assessment` 列表与全量统计，
  返回 JSON 字符串。等级序常量放 core 或 report 供 CLI 过滤共用，
  避免两处各写一份。
- `freebie_radar/cli.py`：scan 子命令加 `--json`、`--min-level`
  参数与分发；退出码判定保持基于全量评估结果。
- 不动 `core.py` 的评分与校验逻辑（如需等级序常量，可放 core）。

### 定时扫描模板

- 新增 `examples/scheduled-scan.yml`：GitHub Actions 工作流模板，
  注释说明复制到自己仓库 `.github/workflows/` 后如何改。
  内容要点：
  - `on.schedule` 每日定时（cron 用 UTC，注释换算北京时间示例）+
    `workflow_dispatch` 手动触发；
  - 从仓库 secret `FREEBIES_JSON` 写出 `freebies.json`（配置不进
    仓库），或注释说明私有仓库可直接提交配置二选一；
  - `pip install git+https://github.com/ZDirectx-dev/freebie-radar.git`
    安装（尚未发布 PyPI 前的装法，注释标明）；
  - 运行 `freebie-radar scan --json --min-level warning`，
    输出存为 artifact；有 critical 时退出码 2 使 job 失败，
    触发 GitHub 失败通知邮件——这就是开箱的提醒渠道；
  - `permissions: contents: read` 最小权限。
- README 新增「定时扫描与提醒」小节：模板用法、secret 配置步骤、
  本地 cron 一行示例（利用退出码 2 触发邮件/脚本）、JSON 字段表。
- README 路线图勾掉「GitHub Actions 定时扫描模板」。

### 测试

沿用 unittest + 覆盖率 95% 门槛，新增用例覆盖：

- JSON 结构：字段齐全、类型正确、`schema_version`、`generated_on`
  随 `--today`、summary 全量统计、排序与文本 scan 一致。
- `next_deadline` 三种情形：到期 / 闲置删除 / 无期限为 null；
  已过期时 `days_left` 为负。
- `--min-level` 各档过滤、过滤为空的文本与 JSON 表现、
  与 `--json` 组合、非法值报错退出码 1。
- 退出码：有 critical 时 `--json` 与 `--min-level ok` 均为 2；
  过滤掉 critical 的档位不存在（critical 是最高档），但
  `--min-level critical` 且无 critical 时为 0；
  配置错误时 JSON 模式 stdout 无输出、退出码 1。
- 含控制字符/引号的资源名在 JSON 中正确转义且可被 `json.loads` 还原。
- 模板文件存在性与关键内容（schedule、secret 名、退出码用法）
  以简单文本断言锁定，防止模板与 CLI 参数漂移。

## 风险与取舍

- JSON 字段一旦发布即成契约，故首版只放确定需要的字段，
  靠 `schema_version` + 只增不改控制演进。
- 模板用 `pip install git+...` 而非 PyPI：发布 PyPI 是独立事项，
  本次不做，模板注释中标明将来可换。
- GitHub Actions 的 schedule 在仓库不活跃时可能被停用、cron 有延迟，
  README 中如实说明，不承诺准时。
