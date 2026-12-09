# 对审查报告 v2 的回应（原作者复核 + 补充意见）

- 日期：2026-12-09
- 回应对象：`docs/code-review-v1.3.0-v2.md`
- 性质：v1 作者对 v2 修订的独立复核结论、认错记录、以及对 v2 方案的 6 处补充修正建议
- 状态：待评审确认后按批次实施

---

## 一、独立复核结论（不采信原文，本机重测）

| v2 主张 | 本机复核 | 结论 |
|---|---|---|
| B4 推翻：`path()` 3.13/3.14 可用 | `uv run --python 3.13/3.14`：`path.__module__ = importlib.resources._functional`，两版本均正常 | **接受推翻。v1 事实错误，我认错** |
| B13：首次 addproject 无表即败 | `HOME=/tmp/fresh` 复现 `no such table: projects` | 属实，【高】定级合理 |
| B14：文档 `Info` 大写 + 相对路径示例 | `docs/快速开始.rst:20` `mkdir -p project/{Analysis,Info,Filter}`、`:26` `-d project` 均在 | 属实 |
| B12：`-m` 入口可用 | `python -m annoeva.scripts.eva version` 正常 | 属实，接受优先级倒置 |
| B6：token 匹配不依赖 run() 改造 | DB 记录的是 wrapper pid（`annoeva run ... -w <worksh>`，worksh 是独立 argv token）；`sh -c` 链中脚本路径亦以独立 token 存在于子进程 | **接受修正。v1 的"前置依赖"判断错误** |
| B5：flock 论据修正 | Linux 2.6.12+ 在 NFS 上以 fcntl 字节锁模拟 flock，v3/v4 均可用；真实风险是锁服务挂起阻塞持锁者 | 接受修正 |
| B9：run() 开篇 `"w"` 截断在跑任务日志 | 源码直证（`open(f'{worksh}.o', "w")` 在任何校验之前） | 属实，v1 遗漏 |
| B10 扩大：3 处 finally NameError 掩盖原始异常 | `addproject/dele/stat` 均为 `try: tbj = SQLiteDB(...)` + 裸 `finally: tbj.close_db()` | 属实 |

**v1 的两处事实错误（B4、B6 依赖关系）根源相同：凭记忆断言而未实测。** v2 的 B16（无测试 CI）正是此类错误的制度性解药，完全同意补入。

## 二、对 v2 方案的补充修正（6 处）

### R1 · B9 锁文件位置与 B5 自相矛盾【建议修正】

v2 建议锁放 `{workdir}/Analysis/.work.lock`。但 workdir 在集群上几乎必然位于 NFS——B5 刚论证过"NFS 锁服务挂起会阻塞持锁进程"，B9 的 flock 若打在 NFS 上，抢锁调用本身可能挂死 run()，重蹈 B3 覆辙。

**建议**：锁文件放 `ANNOEVA_HOME/locks/<proid 或 workdir 哈希>.lock`（本地盘），与 cron.lock 同域。代价：依赖 B17（路径收敛）先行；跨节点手动 run 不互斥（与 B5 的 cronnode 决策一致，文档标注）。若坚持 Analysis 内锁文件（可见性优点），需接受 NFS 挂起风险并在文档声明。

### R2 · B3 心跳粒度【建议修正】

v2 建议"扫描开始写 last_scan"。合法长扫描（项目多、多个 5 秒宽限、autoconf 正常耗时累计）会使心跳年龄虚高 → 抢锁失败的后继 cron 误报停摆。

**建议**：心跳在**扫描循环内每处理完一个项目刷新一次**；停摆阈值取"明显大于单项目最坏耗时"（如 autoconf_timeout + 宽限 + 余量）。另外停摆告警自身需去重（如 `last_alert` 时间戳，1 小时内不重发），否则停摆期间每 18 分钟一条 webhook——我们在 autoconf 重试上刚消灭的轰炸模式会在告警层复活。

### R3 · B11 SQL 时区偏差【必须修正】

v2 给出的 `etime < datetime('now','-30 days')`：SQLite `datetime('now')` 是 **UTC**，而 `etime` 由 `datetime.now()` 写入，是**本地时间**。本机实测差 8 小时（CST）。后果：清理阈值偏移 8 小时（边界项目提前/延后删除，审计对不上账）。

**修正**：`etime < datetime('now','localtime','-30 days')`。

### R4 · B6 realpath 归一的实现边界【建议细化】

同意 token 相等为主、realpath 归一为辅，但注意：
- `proc.cwd()` 对 zombie/内核线程/权限不足会抛 `AccessDenied/NoSuchProcess/ZombieProcess`——归一分支必须包裹异常并保守返回 False；
- 建议**先做纯 token 相等（零系统调用开销），失配再走 realpath+cwd 归一分支**，避免对全表进程扫描时每个进程都付一次 cwd() 代价；
- `AccessDenied → return pid_exists` 后门改 False：同意，且 `kill_worksh_tree` 已如此，三处统一后行为一致。

### R5 · B8 killpg 的前置身份校验【建议细化】

同意 `start_new_session=True` + `killpg` 补 double-fork 盲区。但 `os.killpg(os.getpgid(pid))` 在 pid 已被复用时可能杀到无关进程组——**必须先过 B6 的 token 身份校验，确认 pid 本人后才取 pgid 动杀**；`getpgid` 对已退出 pid 抛 ProcessLookupError，需捕获。顺序：token 验明 → getpgid → killpg → psutil 树兜底。

### R6 · B12 crontab 行的解释器路径【提示】

`-m` 入口首选同意后，`conf_cli` 写 crontab 时 `sys.executable` 可能含空格（conda 环境名带空格并不罕见），crontab 行必须 `shlex.join`。v2 已提，此处确认覆盖到 `add_cron` 的两行注册命令，不止 autoconf 链。

## 三、对 v2 重点问题的表态

1. **B6 realpath**：要，按 R4 的两级匹配实现。
2. **B3 默认 10 分钟**：同意方向（"正常耗时数倍"而非"最坏情况"）。在拿到集群 p95 前以 10 分钟为默认 + 可配置，超时判 err 语义接受——慢而合法的 autoconf 被误杀后会在下轮自动重试（err 可重试语义已存在），误报代价有界。
3. **B9 flock**：同意选型，锁位置按 R1 改本地；`--force` 允许截断并文档标注。
4. **B8 钩子失败**：同意"警告 + 继续本地 kill"。
5. **B5 cronnode**：同意只拦 cron，人工命令是逃生门。
6. **B11 保留 30 天 + CSV**：同意，SQL 按 R3 修时区；err 与 done 同等 30 天。
7. **B1 存量迁移**：同意只做 `doctor` 候选清单，不自动迁移。
8. **autoconf 移出 cron（结构性）**：**支持，列为第四批独立议题**。统一为"cron 只 claim + launch，一切执行走 wrapper"后，单轮扫描时长有上界，B3 超时降级为 worker 侧保险，B15 的日志方案也统一。代价：autoconf 需要类似 `running` 的中间态与收尾探测（可复用 sign + 进程探测模式），改动面大于前三批，不应与止血修复捆绑。

## 四、批次确认

接受 v2 重排。建议执行顺序：

- **第一批**：B13 → B1 → B6（B1 先行满足依赖）∥ B3 ∥ B14（文档，零风险）
- **第二批**：B2、B10、B15、B7、B12、B16
- **第三批**：B17 → B5、B9（含 R1）、B8（含 R5）、B11（含 R3）、B18、B4 清理 + B4a
- **第四批（结构性，另立议题）**：autoconf worker 化

每批独立 commit + 测试回归，第一批完成后即可发 patch 版本止血，不必等全量。

## 五、认错记录

- v1 B4"3.13 已移除 path()"：**错误**。凭 3.11 弃用公告外推，未验证 3.13 实际行为（弃用已撤销、函数重新实现）。
- v1 B6"token 匹配需先改造 run()"：**错误**。混淆了 DB 记录的 wrapper pid 与 sh -c 中间进程。
- v1 B5 flock 论据、B9 遗漏日志截断、B10 遗漏 finally 缺陷：不完整，v2 修正/补全均接受。

教训与 B16 一致：**断言必须有实测或源码行号背书**。本报告所有复核命令与输出已在会话中留痕。
