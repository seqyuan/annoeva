# 安装与初始化

## 安装

```bash
pip install annoeva
```

要求 Python ≥ 3.8.1。依赖：click、PyYAML、pandas、psutil、colorama。

验证：

```bash
annoeva --version
annoeva version
```

## 项目目录要求

每个被监控的项目 workdir **必须包含三个子目录**（Linux 区分大小写，`info` 必须小写）：

```text
<workdir>/
├── info/
│   └── info.xlsx      ← 客户信息搜集表（只检测存在性，可以是 0 字节占位文件）
├── Filter/
│   └── GO.sign        ← 数据就绪标记（只检测存在性，不校验内容）
└── Analysis/          ← autoconf.sh / work.sh / 日志 / sign 都在这里生成
```

逻辑判断要点：

- `info.xlsx` **只检测存在性**，不解析内容；不需要信息搜集表的项目 `touch info/info.xlsx` 即可（v2.3.1 起 0 字节占位文件也算就位）。
- `GO.sign` 必须在**数据完整就位后**再创建；系统只检测存在性。
- 三个子目录缺任何一个，项目停在 `dirstat=N`；交互式执行时会打印缺失目录（cron 里不打印，避免每 18 分钟一封邮件）。

## 初始化：`annoeva conf`

```bash
annoeva conf
```

这一步做四件事：

1. 打印**生效配置文件路径**（`~/.annoeva/annoeva.yaml`，自定义写这里，升级不覆盖）与包内默认配置路径（只读，勿编辑）。
2. 创建 `~/.annoeva/` 目录并初始化 SQLite 数据库 `projects.db`。
3. 向 `annoeva.yaml` **合并**缺失的默认键（`cronnode` 默认本机主机名、`webhook.url: null`、`autoconf` 示例）。绝不文本追加，避免重复键覆盖用户配置。
4. 注册/升级两条 crontab（带 `# annoeva:cron:N` 标记，幂等，重复执行不产生重复行）：

```cron
*/18 * * * * annoeva cron -m 1   # annoeva:cron:1
7 3 1 * * annoeva cron -m 2      # annoeva:cron:2
```

!!! note "为什么清理任务是 3 号 03:07 而不是 00:00"
    `*/18` 在每小时的 :00 也会触发，每月 1 号 00:00 两条任务会撞车抢锁；03:07 永不与 `*/18` 重合，保证月度清理真正执行。

安全细节：

- 修改 crontab 前**先备份**到 `~/.annoeva/crontab.bak.<时间戳>`。
- 读取现有 crontab 失败时**中止且不做任何修改**（防止把用户其它任务清掉）。
- 若配置了 `cronnode` 且与本机不符，`conf` 拒绝执行并提示去指定节点操作。

## 自定义数据目录：`ANNOEVA_HOME`

默认所有状态文件在 `~/.annoeva/`。可用环境变量覆盖：

```bash
export ANNOEVA_HOME=/data/annoeva-home
annoeva conf
```

- 相对路径会被立即规范化为绝对路径（shell 与 cron 的 cwd 不同，必须一致）。
- 设置后 `conf` 会把 `env ANNOEVA_HOME=...` 前缀**固化进 crontab 行**，否则 cron 的裸环境会读到另一个 DB。

!!! warning "存储要求"
    SQLite WAL 与 flock 都假设**本地磁盘语义**。`ANNOEVA_HOME` 不要放在 NFS 上；项目 workdir 可以在 NFS 上。多节点共享同一个 `ANNOEVA_HOME` 而又不配 `cronnode` 会产生跨节点状态分歧（见[故障排查](troubleshooting.md)）。

## 目录内容一览

| 路径 | 用途 |
|---|---|
| `~/.annoeva/projects.db` | 状态真相源（SQLite，WAL 模式） |
| `~/.annoeva/annoeva.yaml` | 生效配置 |
| `~/.annoeva/cron.lock` | cron 全局互斥锁 |
| `~/.annoeva/locks/<proid>.lock` | 每项目 run 互斥锁 |
| `~/.annoeva/locks/<proid>.autoconf.lock` | 每项目 autoconf 互斥锁 |
| `~/.annoeva/last_scan.json` | 扫描心跳（停摆告警依据） |
| `~/.annoeva/last_alert.json` | 停摆告警去重状态 |
| `~/.annoeva/notify_dedup.json` | 告警去重状态 |
| `~/.annoeva/archive/` | 月度清理的 CSV 归档 |
| `~/.annoeva/crontab.bak.*` | crontab 修改前备份 |
