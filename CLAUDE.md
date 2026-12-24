# 公开数据仓库

- 本仓库只放独立采集脚本（`pipeline/`）、全部工作流和数据分支。不要在文档、代码、日志或产物中公开下游服务的名称、网址、私有仓库地址或密钥。
- 需要引用 `src/`、`public/` 代码的管道（scan、overseas、etf-market、etf-t0、company、funds、fund-companies）由 `APP_REPOSITORY` 指定的外部仓库维护，工作流从 `app/pipeline` 运行。它们引用新的目录时，要同步补充 `data.yml`、`funds.yml` 的 `sparse-checkout`。
- 改数据文件的字段或路径时，同步修改下游读取方。先发布兼容两种格式的读取方，再改产物。
- `data`、`news`、`weather`、`events`、`qa`、`history`、`history-hk`、`history-index` 分支由 Actions 写入，不要手工提交。`data` 分支每个交易日会被单个提交覆盖。
- 外部调度依赖 `news.yml` 和 `flights.yml`，不要单独改名。OpenSky 数据只推送到指定接口，不提交到仓库。
- 测试：`python3 -m unittest discover tests`
