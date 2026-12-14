# 本地受控发布目标

`deploy_static` 默认可将产物发布到本目录下的任务子目录。

生产请通过 `DEPLOY_TARGETS_JSON` 配置预登记路径，例如：

```json
{"local-static":"data/publish","intranet-nginx":"/var/www/agent-sites"}
```
