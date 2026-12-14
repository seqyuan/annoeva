# 故障排查

## 第一原则：err ≠ 失败

`err` 的准确语义是「**扫描器无法核实项目仍在运行，且没有 sign**」。流程可能仍在正常推进——尤其是 SGE/集群场景：真正的计算在计算节点上，本机只剩投递/监控进程，甚至本机进程已死而作业还在跑。

**项目真实终态以 `work.sh.sign` 出现 + 调度器作业清空为准，而不是 stat 的 err。**

## 场景一：stat 显示 err，但流程疑似还在跑

典型特征组合：`pstat=err`、`pid=0`、`stime=''`、`run_num=2`、`wrapper.log` 里有多行「正在执行（锁被占）」。

解读：每次「锁被占」都对应一次派发，而派发的前提是 `pstat='-'`——`'-'` 只来自 rerun。多行拒绝 ≈ 多次 rerun 都没杀掉真实执行者（它在扫描节点看不见的地方），于是「rerun 重置 → 派发被拒 → 又判 err → 又 rerun」循环。

**核实清单（按顺序）：**

```bash
# 1. DB 视角
annoeva stat -p <proid>

# 2. 谁还持有执行锁（flock 随进程死亡自动释放，锁被占=有活进程）
lsof ~/.annoeva/locks/<proid>.lock

# 3. 本机进程（在每个可能的节点上各跑一次，不只是当前节点）
pgrep -af 'work.sh'
pgrep -af 'annoeva run -p <proid>'

# 4. 调度器作业
qstat | grep <项目关键字>

# 5. 进度证据：日志是否还在增长、任务表是否还在更新
ls -la <workdir>/Analysis/work.sh.{o,e,sign}
tail -f <workdir>/Analysis/shell/*.log     # 按实际流程调整
```

**处置决策：**

| 核实结果 | 动作 |
|---|---|
| 确实在跑 | **不要 rerun / delete**。让它跑完；或走[交接班工作流](commands/rerun.md#handover)（touch sign + rerun 判 done，不碰进程） |
| 锁无持有者、无作业、无 sign | 真失败。看 `work.sh.e` 修复后 `rerun -p`（断点重跑）或 `rerun -p -a`（全量） |
| 锁无持有者、sign 已存在 | 流程其实成功了，只是状态没对齐。`rerun -p` 即判 done |

!!! danger "为什么不能直接 rerun/delete"
    kill 的身份校验依赖**本机进程表**。执行者跨节点或 AccessDenied 时会被判 NOT_RUNNING（「查过，确实没有」），rerun 照样重置、delete 照样删行——而流程还在跑。delete 尤其危险：记录没了，流程变成无追踪孤儿，继续往 Analysis 写结果。

## 场景二：wrapper.log 里反复出现「正在执行（锁被占）」

```text
项目 X 正在执行（见 annoeva stat -p X）；如确需强制执行请加 --force（将截断在跑任务的 .o/.e 日志）
```

- 这是 run wrapper **抢锁失败、什么都没做**的记录：没执行、没碰日志、没写库、退出码 0。
- 「将截断日志」是对 `--force` 的**警告**，不是已发生的事实。
- 每行对应一次「DB 认为没在跑（pstat='-'）但锁持有者认为在跑」的分歧时刻。偶发一两次是 rerun 后旧 wrapper 未死透的瞬时碰撞（扫描器会自愈认领真实 pid）；**反复出现**按场景一核实。
- **不要用 `--force` 解决**：它跳过锁，两个 wrapper 并行会截断在跑任务的日志，还可能让旧 sign 给新 run 判卷（假 done）。

## 场景三：项目卡在 `-` 不动

```bash
annoeva stat -p <proid>     # 看 dirstat/info/data/autoconf 哪一环是 N
```

| 卡点 | 原因 | 处理 |
|---|---|---|
| `dirstat=N` | 缺 info/ Filter/ Analysis/ 之一（注意大小写） | 补目录 |
| `info=N` | info/info.xlsx 不存在（不校验内容） | 放入文件 / 特殊项目用 `touch` 建占位文件 |
| `data=N` | Filter/GO.sign 不存在 | 数据就位后创建 sign |
| `autoconf=err` | 配置程序失败，每 18 分钟自动重试 | `stat -p` 看 autoconf.sh.e 尾部与最近尝试时间 |
| `autoconf=running` 很久 | worker 挂死 | 看 conf_pid 是否存活、wrapper.log |
| 全部 Y 仍不动 | cron 没在跑 | 看 stat 首行心跳；`crontab -l`；cronnode 是否匹配 |

## 场景四：stat 首行红色「cron 已 N 分钟未成功扫描」

- crontab 丢失 / cron 服务停了 / 本机不是 cronnode。
- 持锁扫描挂死（心跳会指向具体项目+阶段）：检查该项目的 autoconf/存储挂载，必要时终止持锁的 cron 进程（锁随进程死亡自动释放）。
- 停摆告警（webhook）每小时最多一次，不会刷屏。

## 场景五：work.sh.e 里大量 `du: 无法访问...`

若流程自带磁盘配额监控（如 qsub 包装调 du 查看 cellranger 中间目录），`fork0/chnk*/_queued_locally` 等目录算完即清理，du 报「目录不存在」是**噪音**，与状态判定无关。看日志要抓真正的报错行，不要被尾部噪音带偏。

## 日志文件速查

| 文件 | 回答的问题 | 生命周期 |
|---|---|---|
| `work.sh.o` / `.e` | 流程为什么失败 | 单次执行，`'w'` 截断 |
| `autoconf.sh.o` / `.e` | 配置为什么失败 | 单次尝试；历史轮转 `autoconf_时间戳.o/.e`（每类 10 份） |
| `wrapper.log` | annoeva 为什么没能把流程跑起来/跑完 | 追加，1MB 轮转一代（`.1`） |
| `work.sh.sign` | 本轮是否成功（整条 && 链全过才写） | rerun -a 删除；run 执行前删除 |
| `~/.annoeva/last_scan.json` | 扫描是否停摆、停在哪 | 每阶段原子覆写 |

## 跨节点部署纪律

- `ANNOEVA_HOME` 必须在**本地磁盘**，且只让 **cronnode 一台**跑 cron（YAML 配 `cronnode`）。
- 人工 stat/rerun/delete 不受节点限制，但 **kill 只能杀本机进程**；计算节点作业靠 `kill_hook`（qdel 包装）。
- 在错误节点上 rerun 一个别节点在跑的项目 = 大概率 NOT_RUNNING 误判 + 状态重置。先 `lsof`/`pgrep` 定位执行者所在节点，去那台机器操作。
