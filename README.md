# 📡 Freebie Radar · 白嫖雷达

> 免费额度最怕的不是不够用，而是悄悄过期、闲置被删、用满了才发现。

Freebie Radar 是一个零依赖的 Python 小工具，用来追踪免费云电脑、云存储、AI 积分、GPU 时长等资源的：

- 到期日
- 闲置删除期限
- 额度使用百分比
- 上次真实使用日期
- 综合风险分数

它会把最危险的资源排在最前面，并能导出 Markdown 或漂亮的单文件 HTML 面板。

## 快速开始

需要 Python 3.10+，无需安装第三方依赖。

```bash
cp examples/freebies.example.json freebies.json
python3 -m freebie_radar scan
```

输出示例：

```text
📡 Freebie Radar · 白嫖雷达

🟡 留意  Example Storage [storage] · 1 TB  风险 40/100
   76 天后到期/闲置删除；额度已用 82%
```

## 添加资源

```bash
python3 -m freebie_radar add "My Cloud" \
  --category cloud \
  --quota "4 vCPU / 8 GB RAM" \
  --used-percent 20 \
  --expires-on 2027-03-15 \
  --url "https://example.com/console"
```

## 记录真实使用

```bash
python3 -m freebie_radar touch "My Cloud"
```

> 小提醒：记录的是“真实使用”，不是为了绕过服务商规则而人为保活。

## 导出报告

```bash
# Markdown
python3 -m freebie_radar report -o report.md

# 单文件 HTML 面板
python3 -m freebie_radar report --format html -o dashboard.html
```

## 风险等级

| 等级 | 分数 | 含义 |
|---|---:|---|
| 🟢 正常 | 0–17 | 暂无明显风险 |
| 🟡 留意 | 18–44 | 未来一两个月需要关注 |
| 🟠 警告 | 45–74 | 额度、闲置或期限已经值得处理 |
| 🔴 紧急 | 75–100 | 即将过期、已过期或额度几乎用满 |

`scan` 在发现紧急资源时返回退出码 `2`，方便接入 cron、GitHub Actions 或自己的提醒脚本。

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
      "last_used_on": "2026-12-15",
      "url": "https://example.com/cloud",
      "notes": "不要在这里保存密码、Token 或 Cookie"
    }
  ]
}
```

## 开发

```bash
python3 -m unittest discover -s tests -v
```

## 路线图

- [ ] Telegram / 企业微信 / 邮件提醒
- [ ] 从 CSV 导入资源
- [ ] 额度历史曲线
- [ ] GitHub Actions 定时扫描模板
- [ ] Android 小组件数据导出

## 安全说明

配置文件只记录资源名称、额度和日期。**不要**把密码、API Key、Cookie、Token 写进配置或提交到仓库。

## License

MIT
