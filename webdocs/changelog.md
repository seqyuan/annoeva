# 更新日志

## v2.3.1（2026-12-10）

- **`info.xlsx` 只判存在性**：去掉 v2.1.0 引入的 `getsize > 0` 门槛（C18）。annoeva 从不解析该表（读取由 autoconf 负责），不需要信息搜集表的项目现在 `touch info/info.xlsx` 即可被扫到，0 字节占位文件算就位。
- 保留 D7 的 `try/except OSError`：`isfile` 与 `rm`+重传竞争时不抛异常、不跳过该项目本轮其余阶段。
- 代价（已知并接受）：半截上传可能先判 `info=Y` → autoconf 失败 → 走既有 `err` 无限重试自愈，无需人工。

## v2.3.0（2026-12-10）

- **rerun sign 契约**：不加 `-a` 时，`work.sh.sign` 存在 → 直接判 `done`（etime=sign mtime），不 kill、不触发 kill_hook、不删日志、不重跑；支持操作员交接班时人为创建 sign。sign 不存在 → 原重置路径（只删 `.o/.e`）。`-a` 保持全量重置且仍删 `.sign/.o/.e`。详见 [rerun](commands/rerun.md)。

## v2.2.7（2026-12-10）

- G6：rerun/delete 的 kill 不再以 `pstat='run'` 为前提——err 行也可能挂着活着的 hung 执行者，跳过 kill 会制造无追踪孤儿（实地事故根因）。
- G6：`AccessDenied` 无法验证 pid 身份 → REFUSED → FAILED 中止，绝不等同于「没在跑」。
- G7：work 侧启动失败判 err（不再自愈重试），按事件告警一次。
- G8：成功 rerun 发 webhook 审计（host/项目/操作模式/原状态）。
-  guarded writes：启动记录、pid 改写均带所有权条件，消灭 `pstat='-'` 却带 pid/stime 的自相矛盾行。

## v2.2.6（2026-12-10）

- etime 回归修复：记录**结束**时刻而非开始时刻（12 小时流程不再把启动时间当结束时间）。
- 「未写入项目状态」提示措辞改为原因无关（并发变更/行删除/手动执行统一覆盖）。
- 启动失败告警去重（launch 类，1 小时）。

## v2.2.5（2026-12-10）

- F 系列：干预路径可见性 + 守卫式 work 收尾。
- F6：残留 sign 删不掉（ESTALE/EROFS/EACCES）→ 拒绝执行并判 err，杜绝旧 sign 给本轮判卷。
- F2：收尾 UPDATE 带所有权守卫，被删行/并发重置不再触发假 err 告警。
- F1：启动失败（Analysis 不可写等）发告警，不再静默停在 `-`。
- F4：SQLite busy_timeout 5s，第二写者等待而非瞬间 locked。
- F7：stat 隐藏未传信息表项目时明确告知。

## v2.2.4（2026-12-10）

- stat 两周过滤改用 `pd.DateOffset`（规避 numpy≥2.5 弃用）。
- 运行时依赖瘦身；锁修复；**退出码契约**：run err → exit 1，rerun/delete 中止 → exit 1。

## v2.2.3（2026-12-09）

- rerun 重置 conf_pid；杀掉 autoconf worker 后不留 `running` 假状态。
- stat proid 列宽 27 → 40，真实项目编号不再截断。

## v2.2.0 – v2.2.2（2026-12-09）

- autoconf worker 化：慢/挂死配置不再拖累整轮扫描；每项目 autoconf flock + 原子认领 + 所有权收尾。
- 坏 YAML 可读化：配置错误写入 `autoconf.sh.e` 而非裸 traceback。
- autoconf 日志按时戳归档（每类 10 份上限）；err 无限重试在 stat 中可见（最近尝试时间）。
- decosh 内置 autoconf.sh 命令链；run 前幂等自愈双保险。

## v2.1.x 及更早

- 扫描心跳 + 停摆告警；cronnode 校验；cron 全局 flock。
- wrapper 输出从 DEVNULL 改为 `wrapper.log`（1MB 轮转），异常不再无声。
- 进程身份校验（cmdline 形态匹配，防 pid 复用误杀）；三态 kill。
- webhook 通知（企业微信/飞书/钉钉/Slack 自动识别）+ 多级去重。
- 月度清理先归档 CSV 后删除；crontab 幂等注册与备份。
