# cron — 定时扫描

## 用法

```bash
annoeva cron -m 1    # 项目状态更新与自动执行（crontab 每 18 分钟）
annoeva cron -m 2    # 清理一个月前已完成/失败的项目（crontab 每月 1 号 03:07）
```

由 `annoeva conf` 自动注册，一般无需手动执行。手动 `cron -m 1` 可用于立即触发一轮扫描（与 crontab 互斥，不会双重执行）。

## 模式 1：扫描流程

```mermaid
flowchart TD
    A["cron -m 1"] --> B{"本机 = cronnode？<br/>（未配置则跳过校验）"}
    B -->|否| B1["拒绝执行 exit 1<br/>按小时去重发「节点不匹配」通知"]
    B -->|是| C{"抢全局 cron flock（非阻塞）"}
    C -->|被占用| C1["跳过本次调用<br/>检查心跳：停摆超 36 分钟则告警（1h 去重）"]
    C -->|拿到| D["选取 pstat IN ('run','-') 的项目<br/>写 pass_start 心跳"]
    D --> E["逐项目串行执行 7 个阶段：<br/>dirstat → info → data →<br/>autoconf_launch → check_autoconf_stat →<br/>at_sh_v2（派发 run）→ check_work_stat"]
    E --> F["每个阶段开始时写心跳<br/>（挂死时精确指向项目+阶段）"]
    F --> G{"单项目抛异常？"}
    G -->|是| G1["errors 计数 +1，打印，继续下一个<br/>（一个坏项目不中断整轮）"]
    G -->|否| H
    G1 --> H["pass_end 心跳：项目数 / 耗时 / errors"]
    H --> I["释放锁"]
```

各阶段的判定细节见 [状态机](../states.md)、[autoconf](autoconf.md)、[run](run.md)。

### 心跳与停摆告警

- 心跳文件 `~/.annoeva/last_scan.json`：`{ts, proid, phase}`，每阶段**开始时**原子写入——挂死时它指向确切的「案发现场」。
- 健康的空扫描也会心跳（pass_end 带项目数与耗时，是性能数据点）。
- 锁被占用时检查心跳：超过 **2×18=36 分钟**未更新 → 持锁者疑似挂死（如不可中断的 NFS  syscall），发停摆告警（1 小时去重），提示最后停在哪个项目/阶段。
- `stat` 首行永远显示心跳摘要；超过 3×18 分钟红色警告。

### 并发安全

- 全局 flock 串行化所有 `cron -m 1`（手动 vs crontab、两个重叠的 crontab tick）。
- 持锁进程死亡时 OS 自动释放锁，不会永久卡死。
- 项目级另有 run / autoconf 两把 flock + 原子认领，见 [run](run.md)。

## 模式 2：月度清理

```mermaid
flowchart TD
    A["cron -m 2"] --> B{"cronnode 校验 + 全局锁"}
    B -->|通过| C["选取 pstat IN ('done','err')<br/>且 etime 非空 且 etime < 30 天前"]
    C --> D{"有命中？"}
    D -->|无| D1["打印「无超过保留期的项目」"]
    D -->|有| E["整表导出 CSV 归档到<br/>~/.annoeva/archive/cleanup_时间戳.csv"]
    E --> F["逐行 DELETE，提交"]
    F --> G["打印「已归档并删除 N 个项目」"]
```

- 截止时间用 **Python 本地时钟**计算（与写 etime 同一时钟）；SQLite `datetime('now')` 是 UTC，会按timezone偏移错切边界。
- 空/NULL etime 被显式排除（空字符串排序在任何日期之前，会被误删）。
- **先归档后删除**，记录可追溯。
- 目的：控制 `stat` 输出量。建议保留 crontab 的每月 1 号 03:07 触发（避开 `*/18` 的 :00 撞车）。
