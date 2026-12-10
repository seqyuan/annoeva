# 配置说明

生效配置文件：`~/.annoeva/annoeva.yaml`（或 `$ANNOEVA_HOME/annoeva.yaml`）。
用 `annoeva conf` 查看路径；**不要编辑 site-packages 里的包内默认配置**，升级会被覆盖。

## 完整配置示例

```yaml
# 执行扫描的节点（短主机名即可，比较时忽略域名与大小写）
cronnode: bj-sci-login

# 各产品类型的自动配置程序路径
autoconf:
  scrna: /seqyuan/scrna_autoconf
  atac: /seqyuan/atac_autoconf
  wgs: /seqyuan/wgs_autoconf

# 错误/事件通知 webhook（企业微信 / 飞书 / 钉钉 / Slack 通用格式自动识别）
webhook:
  url: https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxx

# 调度器侧 kill 钩子（按产品类型），例如 qdel 包装脚本
kill_hook:
  scrna: /seqyuan/hooks/qdel_scrna.sh

# autoconf 超时秒数（默认 600）
autoconf_timeout_seconds: 600
```

## 各键的逻辑判断

### `cronnode`

- `cron -m 1/2` 执行前校验：配置值与本机主机名（取短名、忽略大小写）不一致 → **拒绝执行**，退出码 1，并按小时去重发送「cronnode 不匹配」通知。
- **人工 `stat` / `rerun` / `delete` 不受此限制**（它们是逃生门）。
- `annoeva conf` 在非 cronnode 上也会拒绝注册 crontab。
- 未配置时不校验——多节点共享 `ANNOEVA_HOME` 的部署**务必配置**，否则每台机器的 cron 都会扫描并写状态，而进程表只有本机可见（跨节点误判 err 的根源）。

### `autoconf`

- `autoconf: {<ptype>: <程序路径>}` 映射。`addproject -t <ptype>` 与 `pautoconf -t <ptype>` 都以此键查找。
- 程序可以是复合命令（用 shlex 解析，支持参数与引号）。
- 找不到对应 ptype 的配置 → autoconf 判 `err`，原因写入 `autoconf.sh.e`。
- 用 `annoeva pautoconf -a <路径> -t <ptype>` 添加，不要手改出重复键。

### `webhook.url`

- 为空或缺失 → 通知**静默跳过**，不影响任何主流程。
- 按 URL 域名自动识别载荷格式：企业微信 / 飞书 / 钉钉；其它域名用 Slack 兼容的 `{"text": ...}`。
- 发送超时 5 秒，失败只打印（进 `wrapper.log`），**绝不重试、绝不阻塞扫描**。
- 告警去重：同一 (项目, 阶段) 的 err 告警 24 小时内不重发；`rerun` 与判 `done` 会清除去重记录（下一次失败视为新事件，立即告警）。

### `kill_hook`

- `rerun` / `delete` 在本地 kill **之前**无条件调用：`<hook> <proid> <workdir> <pid提示>`。
- pid 提示可能是**空字符串**（本机无进程时）——钩子必须按 proid/workdir 定位作业，**绝不能对空 pid 执行 `kill 0`**（那会信号整个进程组）。
- 钩子在自己的会话里运行；失败只警告，继续本地 kill。
- 典型用途：SGE `qdel` 包装。本地进程树杀不掉计算节点上的作业，必须靠钩子。

### `autoconf_timeout_seconds`

- autoconf worker 执行 `autoconf.sh` 的超时（默认 600 秒）。
- 超时 → 杀进程树、判 `err`、在 `autoconf.sh.e` 追加超时说明。
- 非法值（非正数）静默回退默认值。

## 通知事件一览

| 事件 | 触发条件 | 去重 |
|---|---|---|
| work err | run 判定 err（wrapper 或扫描器收尾，恰好一方发送） | 24h / (项目, work) |
| autoconf err | 首次进入 err（后续重试不重发） | 24h / (项目, autoconf) |
| 启动失败 | Popen 派生失败（work 侧判 err；autoconf 侧回 N 重试） | 1h / (项目, launch) |
| 扫描停摆 | 持锁 cron 的心跳超过 2×18 分钟未更新 | 1h |
| cronnode 不匹配 | 在错误节点执行 cron | 1h |
| rerun 审计 | 每次成功 rerun（含 sign→done 分支），记录操作与原状态 | 不去重 |
