# daily-digest-bot

每日速递机器人：定时拉取 arXiv 新论文和 GitHub star 仓库的新 release，
整理成摘要页面与 JSON。

- `/` 摘要页面
- `/digest.json` 结构化数据，供自动化读取后推送
- `/refresh` 立即刷新
- `/health` 健康检查

每天 07:30（Asia/Shanghai）自动刷新，启动时也会先生成一份。

环境变量：`PORT`、`GITHUB_USER`、`ARXIV_QUERY`、`ARXIV_MAX`、
`WINDOW_HOURS`、`REFRESH_HOUR_CST`、`REFRESH_MINUTE_CST`。

纯 Python 标准库，无第三方依赖。`python3 app.py` 直接运行，
或用仓库内 Dockerfile 构建。
