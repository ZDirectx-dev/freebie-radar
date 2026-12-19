# 📡 Freebie Radar · 白嫖雷达

> 免费额度最怕的不是不够用，而是悄悄过期、闲置被删、用满了才发现。

Freebie Radar 是一个零运行时依赖的 Python 小工具，用来追踪免费云电脑、云存储、AI 积分、GPU 时长等资源的：

- 到期日（`expires_on`）
- 闲置删除期限（固定日期 `idle_deadline`，或「连续 N 天未使用即删」`idle_after_days`）
- 额度使用百分比（`used_percent`）
- 上次真实使用日期（`last_used_on`）
- 综合风险分数（展示分截断到 100，原始分保留用于排序区分）

它会把最危险的资源排在最前面，报告里直接显示最近期限的具体日期并区分「到期 / 闲置删除」，还能导出 Markdown 或单文件 HTML 面板。

## 快速开始

需要 Python 3.10+，无需安装第三方依赖即可从源码运行：

```bash
cp examples/freebies.example.json freebies.json
python3 -m freebie_radar scan
```

也可以安装后使用 `freebie-radar` 命令：

```bash
pip install .
freebie-radar scan
```

下面是示例配置在**基准日期 2026-12-16** 的完整输出（用 `--today` 固定基准日，任何时候运行结果一致）：

```bash
python3 -m freebie_radar -c examples/freebies.example.json scan --today 2026-12-16
```

```text
📡 Freebie Radar · 白嫖雷达

🟡 留意  Example Storage [storage] · 1 TB  风险 40/100
   75 天后闲置删除（2027-03-01）；额度已用 82%
   最近期限：2027-03-01 闲置删除（75 天后）
   备注：限时空间和永久空间最好分开记录
   https://example.com/storage
🟢 正常  Example AI Credits [ai] · 5000 credits  风险 12/100
   46 天后到期（2027-01-31）
   最近期限：2027-01-31 到期（46 天后）
   下次重置：2026-12-31（15 天后，每 30 天）
   备注：积分过期前记得真实使用
   https://example.com/ai
🟢 正常  Example Cloud [cloud] · 4 vCPU / 8 GB RAM  风险 12/100
   89 天后到期（2027-03-15）
   最近期限：2027-03-15 到期（89 天后）
   备注：示例数据，请替换成自己的资源
   https://example.com/cloud
```

> Example Storage 同时设置了固定闲置删除日 2027-03-02 和 `idle_after_days: 90`（上次使用 2026-12-01，推算删除日 2027-03-01），雷达取较早的 2027-03-01。

## 命令一览

| 命令 | 用途 |
|---|---|
| `scan` | 扫描全部资源并按风险排序；有紧急资源时退出码为 `2`；`--json` 输出机器可读 JSON，`--min-level` 按风险等级过滤 |
| `list` | 列出全部资源及各自最近期限 |
| `add` | 添加一个资源，并把整个配置覆盖写回文件（原子写，权限 0600） |
| `touch` | 记录资源被真实使用过，闲置删除日随之顺延 |
| `report` | 导出 Markdown（默认）或单文件 HTML 报告 |

全局选项 `-c/--config`（配置文件，默认 `freebies.json`）**放在子命令之前或之后都可以**；`--today YYYY-MM-DD`（基准日，默认今天）同样可放在只读子命令前后。查看版本用 `--version`：

```bash
freebie-radar --version
```

```bash
python3 -m freebie_radar -c my.json --today 2026-12-16 scan
python3 -m freebie_radar scan -c my.json --today 2026-12-16   # 等价
```

`--today` **只适用于只读命令 `scan`/`list`/`report`**，适合复现历史报告、写确定性测试，以及让 CI 冒烟测试不随日期推移变红。写命令 `add`/`touch` 传 `--today` 会被拒绝（退出码 1），避免把模拟日期误写进配置；`touch` 不带 `--date` 时记录的是真实今天。

## 添加资源

```bash
python3 -m freebie_radar add "My Cloud" \
  --category cloud \
  --quota "4 vCPU / 8 GB RAM" \
  --used-percent 20 \
  --expires-on 2027-03-15 \
  --idle-after-days 14 \
  --last-used-on 2026-12-15 \
  --url "https://example.com/console" \
  --notes "不要在这里保存密码、Token 或 Cookie"
```

`add` 的全部参数：`--category`、`--quota`、`--used-percent`（0–100）、`--expires-on`、`--idle-deadline`（固定闲置删除日）、`--idle-after-days`（连续多少天未使用即删）、`--last-used-on`、`--reset-every-days` 与 `--reset-anchor-on`（滚动重置周期，成对出现）、`--url`（仅 http/https）、`--notes`。日期均为 `YYYY-MM-DD`。

注意：`add` 会读取现有配置、追加新资源后**整文件覆盖写回**（同目录临时文件 + `os.replace` 原子写，权限 0600）；名称与已有资源重名（不分大小写）会被拒绝。配置不存在时自动创建。`add`/`touch` 的读-改-写全程持有文件锁（Unix `flock`，锁文件为同目录 `<配置文件名>.lock`），并发运行不会丢更新；无 `flock` 的平台（如 Windows）降级为无锁，原子写仍保证文件不损坏。锁文件 `<配置文件名>.lock`（权限 0600）会保留在配置同目录（删除会引入竞态），不要提交到版本库——本仓库 `.gitignore` 已忽略 `*.lock`，自己建仓库时也记得加。参数错误、配置内容损坏、重名、资源不存在等失败操作在加锁前校验时就会被拒绝，不会新建锁文件；但若并发改动使问题在锁内复检时才暴露（如预检通过后同名资源被并发加入），锁文件已经创建并会按设计保留（删除锁文件会引入竞态）。文件锁不可重入：同一进程内不要嵌套获取同一配置的锁（`config_lock` 嵌套会阻塞死锁），CLI 本身不会嵌套。

## 记录真实使用

```bash
# 记录为今天使用过
python3 -m freebie_radar touch "My Cloud"

# 补录之前的真实使用日期（不能晚于今天）
python3 -m freebie_radar touch "My Cloud" --date 2026-12-14
```

补录日期**早于已记录的上次使用日期会被拒绝**，防止闲置删除日被误提前；确需更正时加 `--force`。

如果资源设置了 `idle_after_days`，`touch` 后闲置删除日会按「使用日期 + N 天」自动顺延，命令输出会显示新的删除日。

> 小提醒：记录的是“真实使用”，不是为了绕过服务商规则而人为保活。

## 导出报告

```bash
# Markdown（打印到终端）
python3 -m freebie_radar report

# Markdown 写文件
python3 -m freebie_radar report -o report.md

# 单文件 HTML 面板
python3 -m freebie_radar report --format html -o dashboard.html
```

报告文件同样原子写、权限 0600。原子写若在清理临时文件时被中断（Ctrl+C、断电），原文件完好，但同目录可能残留 `.<文件名>.xxxx.tmp` 临时文件，可手动删除，不要提交到版本库。终端、Markdown、HTML 三种报告都会展示备注（`notes`，转义后显示）。Markdown 表格内容会转义，HTML 只允许 http/https 链接，资源名里就算混进 `|` 或 `javascript:` 也不会注入报告；URL 内嵌凭据（`user:pass@host`）、非法端口、双向控制符等也会被拒绝。错误文案、成功提示、清单输出与三种报告统一把控制字符（Cc/Cf/Cs 及行/段分隔符）转成可见转义，因此文件名或资源名里含换行、ANSI 转义序列也不会伪造出假的提示行或篡改终端显示；转义后的路径是显示形式，不能直接复制用于定位文件。

## 定时扫描与提醒

`scan --json` 输出结构化结果（`schema_version: 1`，同版本只增字段不删改），
供 cron、GitHub Actions 或自己的脚本消费；`--min-level {ok,watch,warning,critical}`
只输出不低于该等级的资源。过滤不改变退出码：只要有紧急资源，退出码就是 `2`。

```bash
# 只看警告及以上，JSON 输出
python3 -m freebie_radar scan --json --min-level warning
```

JSON 顶层字段：`schema_version`、`generated_on`（基准日）、`summary`
（全部资源的等级统计，不受过滤影响）、`resources`（过滤后按风险排序）。
每个资源含 `name`、`category`、`quota`、`used_percent`、`score`、`raw_score`、
`level`、`reasons`、`next_deadline`（`date`/`kind`/`days_left`，无期限为 `null`）、
`expires_on`、`idle_deadline`（有效闲置删除日）、`next_reset`（`date`/`days_left`/`every_days`，无重置为 `null`）、`last_used_on`、`url`、`notes`。

**GitHub Actions 定时扫描**：把
[`examples/scheduled-scan.yml`](examples/scheduled-scan.yml) 复制到自己仓库的
`.github/workflows/`，按文件头注释把配置放进 secret `FREEBIES_JSON`。
每天定时扫描，有紧急资源时 job 失败、GitHub 发失败通知邮件，结果 JSON
存为 artifact。**请在私有仓库中使用**：日志与 artifact 含资源名、URL、备注等配置内容，公开仓库对外可见。注意 GitHub 的 schedule 用 UTC 且可能延迟，仓库长期不活跃
时定时任务可能被停用。

**本地 cron**：靠退出码触发后续动作即可，例如每天 9 点扫描、
有紧急资源（退出码 2）或扫描出错（退出码 1）时发邮件（需本机配好 `mail`）：

```cron
0 9 * * * cd ~/freebie-radar && python3 -m freebie_radar scan --min-level warning > /tmp/radar.txt; [ $? -ne 0 ] && mail -s "白嫖雷达：紧急资源或扫描出错" you@example.com < /tmp/radar.txt
```

## 风险等级

| 等级 | 分数 | 含义 |
|---|---:|---|
| 🟢 正常 | 0–17 | 暂无明显风险 |
| 🟡 留意 | 18–44 | 未来一两个月需要关注 |
| 🟠 警告 | 45–74 | 额度、闲置或期限已经值得处理 |
| 🔴 紧急 | 75–100 | 即将过期、已过期或额度几乎用满 |

评分由四部分相加：重置浪费（3 天内重置且用量 <50% +45、7 天内且用量 <50% +30、14 天内且用量 <30% +18；用量 ≥50% 不加分，用量未记录只提示不计分）、最近期限（已过 +100、3 天内 +80、14 天内 +55、45 天内 +30、90 天内 +12）、额度使用（≥95% +45、≥80% +28、≥60% +12）、闲置天数（≥60 天 +25、≥30 天 +12；上次使用日期填成未来也会提示）。展示分截断到 100，超过时报告会同时显示原始分，排序按原始分进行。

退出码语义唯一、互不撞车，方便接入 cron、GitHub Actions 或自己的提醒脚本：

| 退出码 | 含义 |
|---:|---|
| `0` | 成功（含 `scan` 未发现紧急资源） |
| `1` | 参数错误、配置错误或文件错误（打印中文错误，不打印堆栈） |
| `2` | 仅 `scan`：发现紧急（critical）资源 |

## 配置格式

```json
{
  "resources": [
    {
      "name": "Example Cloud",
      "category": "cloud",
      "quota": "4 vCPU / 8 GB RAM",
      "used_percent": 35,
      "expires_on": "2027-03-15",
      "idle_deadline": null,
      "idle_after_days": 14,
      "last_used_on": "2026-12-15",
      "url": "https://example.com/cloud",
      "notes": "不要在这里保存密码、Token 或 Cookie"
    }
  ]
}
```

字段说明：

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | 字符串（必填） | 资源名，不能为空、不能重名 |
| `category` | 字符串 | 分类，默认 `other` |
| `quota` | 字符串 | 额度说明，如 `1 TB` |
| `used_percent` | 数字或 null | 额度已用百分比，必须在 0–100 之间 |
| `expires_on` | 日期或 null | 到期日 |
| `idle_deadline` | 日期或 null | 固定闲置删除日 |
| `idle_after_days` | 正整数或 null | 连续多少天未使用即闲置删除，与 `last_used_on` 联动 |
| `last_used_on` | 日期或 null | 上次真实使用日期 |
| `reset_every_days` | 正整数或 null | 每 N 天重置一次额度，与 `reset_anchor_on` 成对 |
| `reset_anchor_on` | 日期或 null | 重置锚点：上次重置日或开通日，与 `reset_every_days` 成对 |
| `url` | 字符串 | 控制台链接，仅允许 http/https |
| `notes` | 字符串 | 备注 |

滚动重置按锚点推算下次重置日（重置日当天视为刚刷新，下次是一个周期后），
锚点填错会整体偏移——可用服务商控制台显示的下次重置日反推校准。
重置后请及时更新 `used_percent`，否则浪费分会按旧周期用量误判。
含重置字段的配置被旧版本读取会因未知字段报错，请先升级再加字段。

校验是严格的：未知字段、类型错误、`used_percent` 超出 0–100（含超大整数）、非法日期、日期组合溢出、非 http/https 或内嵌凭据的链接、JSON 重复键都会报错。资源级错误会指出是第几个资源的哪个字段；顶层结构错误与重复键只报出键名。

## 开发

```bash
python3 -m pip install -e ".[dev]"

# 测试（180 个用例，覆盖 CLI 五个命令、校验、阈值边界、转义、原子写与文件锁）
python3 -m unittest discover -s tests -v

# 覆盖率（门槛 95%，含分支覆盖）
coverage run -m unittest discover -s tests
coverage report --fail-under=95

# 静态检查
ruff check .
mypy freebie_radar
```

CI 在 Python 3.10–3.14 上跑同样的检查，冒烟测试用 `--today 2026-12-16` 固定基准日，不会随日期推移变红。

## 路线图

- [ ] Telegram / 企业微信 / 邮件提醒
- [ ] 从 CSV 导入资源
- [ ] 额度历史曲线
- [x] GitHub Actions 定时扫描模板
- [ ] Android 小组件数据导出

## 安全说明

配置文件只记录资源名称、额度和日期。**不要**把密码、API Key、Cookie、Token 写进配置或提交到仓库。配置与报告文件以 0600 权限原子写入。

## License

MIT
