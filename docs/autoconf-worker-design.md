# 第四批设计：autoconf worker 化（目标版本 2.0.0）

- 日期：2026-12-09
- 前置：v1.4.0（三批修复已发布，93 tests，CI 矩阵 3.8/3.12/3.13 全绿）
- 需求（用户裁定）：①防重复运行；②autoconf 状态更新与 work.sh 完全同构
- 原则：全部复用 work.sh 已验证机制，不发明新原语

## 架构

```
cron 扫描（秒级，锁快拿快放）                worker（独立进程）
────────────────────────────              ─────────────────────────
autoconf_launch:                          annoeva autoconf -p X [--retry]:
  claim N/err → running（已有）              flock <proid>.autoconf.lock（本地盘）
  Popen worker（start_new_session）          pstat=='run' 拒绝（--force 逃生门）
  记录 conf_pid                              claim 或接管 running（flock 空闲即证明
                                             旧执行者已死，无需轮询）
check_autoconf_stat:                         写 conf_pid = getpid()
  进程探测 → sign → 5s 宽限                  autoconf_run：轮转日志 → generate_shell
  → 复查 DB → Y/err + 跃迁告警               → 执行(timeout 保险) → sign 判定
                                             → 条件 UPDATE 收尾（归属守卫）
```

## 防重复三层（与 work.sh 一一对应）

| 层 | work.sh | autoconf |
|---|---|---|
| 原子认领 | pstat '-'→'run' | autoconf 'N'/'err'→'running'（v1.3.0 已有） |
| 执行锁 | LOCKS_DIR/<proid>.lock | LOCKS_DIR/<proid>.autoconf.lock（独立锁，N2 sanitize） |
| 收尾归属 | WHERE pstat='run' AND pid=getpid() | WHERE autoconf='running' AND conf_pid=getpid() |

手动 `annoeva autoconf` 与 cron 发射走同一 worker 入口 → 手动/自动/手动全互斥。

## 状态机同构要点

1. **sign 判定**：autoconf.sh.sign（已有），worker 与 cron 收尾共用。
2. **跃迁告警**：发射器传 `--retry`（先前态为 err 时），worker 首次 err 通知、重试静默；check_autoconf_stat 以条件 UPDATE 的 rowcount==1 决定是否通知（与 worker 天然互斥，恰一次）。
3. **收尾三段式**：进程在→等；sign 在→Y；宽限后复查 DB→err。照抄 check_work_stat。
4. **崩溃收敛**：worker 死亡未写终态 → 下轮 check 判 err → err 可重试 → 再发射。无永久卡死态。

## 连带变更（必须）

1. **schema 迁移**：新增 `conf_pid` 列；`crt_tb_sql` 内 PRAGMA table_info + 幂等 ALTER TABLE（create if not exists 不会给存量库加列）。
2. **删除扫描开头的无条件 running→N 复位**：worker 化后 running 可能是合法存活的外部进程，无条件复位会抹掉在跑 worker 的状态导致重复发射。陈旧 running 交给 check_autoconf_stat 的探测+宽限收敛。
3. **扫描阶段序**：dirstat → info → data → autoconf(发射) → autoconf_stat(收尾) → launch → stat。上轮发射本轮完成的项目同轮即可启动，实际启动延迟通常远小于 18 分钟。
4. **worker 日志**：worker 自身异常追加 Analysis/wrapper.log（与 run wrapper 同域，1MB 轮转）。
5. **身份匹配**：worker argv 含 `autoconf -p <proid>`，新增 cmdline_matches_autoconf（'autoconf' token + ('-p', proid) 相邻对）。

## 已知边界（诚实声明）

- worker 反复崩溃（发射→秒死→check 判 err→再发射）会每轮告警一次。与 work.sh 的 rerun 循环语义一致；真崩溃值得持续关注，暂不去重。
- 配置与启动异步化后，极端情况下启动延迟一个扫描周期（≤18 分钟）。
- timeout 降级为 worker 侧保险；NFS D 状态挂死只伤单项目，心跳/停摆告警（B3）继续兜底。

## 验收

- cron 发射后扫描立即继续（后续项目不被 autoconf 耗时阻塞）
- 并发 worker 第二个被 flock 拒绝；手动 vs cron 互斥
- 旧 worker 复活不能覆盖新状态（conf_pid 守卫）
- worker 崩溃 → 下轮 err → 自动重试；sign 在而 worker 亡 → 判 Y
- 存量 DB（无 conf_pid 列）打开即自动迁移
- 全量回归 + 新增 worker 测试
