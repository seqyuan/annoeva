# 状态机与字段

状态真相源：`~/.annoeva/projects.db` 的 `projects` 表（SQLite，WAL，busy_timeout 5s）。

## 字段表

| 字段 | 含义 | 取值 |
|---|---|---|
| `id` | 自增主键 | |
| `user` | 登记项目的系统用户 | |
| `proid` | 项目唯一标识（UNIQUE） | 如 `XS05KF23080-21` |
| `ptype` | 产品类型，决定调用哪个 autoconf 程序 | `scrna` / `atac` / … |
| `workdir` | 项目工作目录（入库时规范化为绝对路径，UNIQUE 索引防同目录双项目） | |
| `dirstat` | info/ Filter/ Analysis/ 三目录齐备 | `Y` / `N` |
| `info` | info/info.xlsx 存在（不校验内容，0 字节占位也算） | `Y` / `N` |
| `data` | Filter/GO.sign 存在 | `Y` / `N` |
| `autoconf` | 自动配置状态 | `N` / `running` / `Y` / `err` |
| `conf_stde` | autoconf 错误日志路径 | |
| `worksh` | work.sh 路径 | |
| `pid` | run wrapper 进程 pid（所有权令牌） | |
| `p_args` | wrapper 启动命令 | |
| `stime` / `etime` | 运行开始 / 结束时间（etime 是**结束**时刻） | |
| `pstat` | 项目运行状态 | `-` / `run` / `done` / `err` |
| `run_num` | 重跑计数（rerun 置 2，`-a` 置 0） | |
| `conf_pid` | autoconf worker pid（所有权令牌） | |

## 状态流转

```mermaid
flowchart LR
    subgraph 准备阶段
        N["dirstat/info/data = N"] -->|cron 逐项检查| Y["全部 Y"]
    end
    subgraph 配置阶段
        Y -->|info=Y 且 data=Y| AR["autoconf: running"]
        AR -->|sign 写入| AY["autoconf: Y"]
        AR -->|失败/超时| AE["autoconf: err"]
        AE -->|每轮扫描自动重试| AR
    end
    subgraph 运行阶段
        AY -->|pstat='-' 原子认领| R["pstat: run"]
        R -->|退出码0 且 sign| D["pstat: done"]
        R -->|失败或无法核实| E["pstat: err"]
    end
    E -->|rerun 无 sign| N2["pstat: '-' 重新等待"]
    E -->|rerun 有 sign| D
    N2 --> R
```

**扫描集合**：cron 每轮只处理 `pstat IN ('run', '-')` 的项目。`done` 与 `err` 是终态，**不会被任何自动逻辑再次触碰**——这既是保护（err 项目不会被反复误判），也意味着 err 不会自愈，必须人工介入。

## 关键语义：err ≠ 失败

`err` 的准确含义是：**扫描器无法核实项目仍在运行，且没有成功标记（sign）**。

`check_work_stat` 的判定流程（只处理 `pstat='run'`）：

```mermaid
flowchart TD
    A["pstat = run"] --> B{"DB 里的 pid 是本项目的<br/>run wrapper / bash work.sh？"}
    B -->|是| W["仍在运行，等待下轮"]
    B -->|否/ pid=0| C{"全表扫描本机进程：<br/>有执行本项目 work.sh 的进程？"}
    C -->|有| P["把真实 pid 写回 DB（守卫 pstat=run）<br/>继续等待"]
    C -->|没有| S{"work.sh.sign 存在？"}
    S -->|存在| D["判 done，清告警去重"]
    S -->|不存在| G["宽限 5 秒后复检<br/>（进程 + DB 状态 + sign）"]
    G -->|仍无进程且无 sign| E["判 err，发 webhook 告警"]
    G -->|复检命中| W
```

三个必须知道的边界：

1. **身份校验只认两种进程形态**：`annoeva run … -w <worksh>` 或 `sh/bash/dash <worksh>`。守护进程、被收养的孤儿进程不匹配。
2. **进程表只有本机可见**。执行者在另一台节点、或 `AccessDenied` 读不到 cmdline 时，扫描器「看不见」≠「不存在」。
3. **SGE/集群作业完全不在感知范围内**。本机 wrapper 死了但计算节点作业还在跑 → 判 err，而流程实际在推进。

!!! tip "运维判据"
    项目真实终态以 **`work.sh.sign` 出现 + 调度器作业清空** 为准，而不是 `annoeva stat` 的 err。遇到「err 但疑似在跑」，按[故障排查](troubleshooting.md)的清单核实，**不要直接 rerun/delete**。

## 所有权守卫（并发安全的核心约定）

所有关键写操作都带条件 UPDATE，只有「当前所有者」能写：

| 操作 | 守卫条件 |
|---|---|
| 启动认领 | `pstat: '-' → 'run'` 单条条件 UPDATE，rowcount=1 者胜出 |
| run 收尾 | `WHERE pstat='run' AND pid=本wrapper pid` |
| autoconf 收尾 | `WHERE autoconf='running' AND conf_pid=本worker pid` |
| rerun sign→done | `WHERE pstat IN ('run','-','err')` |

配合三层锁（cron 全局 flock、每项目 run flock、每项目 autoconf flock，全部在**本地磁盘** `ANNOEVA_HOME/locks/`），保证手动与 cron、cron 与 cron 之间不会双重执行。
