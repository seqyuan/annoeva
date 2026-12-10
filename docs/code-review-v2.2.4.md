# annoeva 代码审查 v2.2.4（异常介入路径专项）

- 日期：2026-12-10
- 基线：`38ba015`（Release v2.2.4），工作树干净
- 前序：`code-review-v2.2.0.md`（E1–E10）→ 已随 2.2.1–2.2.4 全部落地
- 本文编号 **F1–F9**，不覆盖 C/D/E 系列；本文只查**实际使用逻辑**，重点是**异常介入**（值班在项目卡住/失败时做的每一个动作）
- 测试基线：**196 passed**（`python -m pytest -q`），`pyflakes annoeva` 干净

---

## 0. 结论

**三层防重复（原子认领 / 本地盘 flock / 收尾归属）与 kill 的身份校验链，我按坏日子逐个场景打了一遍，没有找到新漏洞。**

问题集中在两处，且都不是"状态机会卡死"，而是**介入动作与扫描并发**、**失败路径的可见性**：

| 级别 | 条目 |
|---|---|
| 中 | **F1** 启动失败（Analysis 不可写/不存在）→ 项目永久静默卡在 `pstat='-'`，与"下一轮就启动"在 `stat` 上逐字同形 |
| 中 | **F2** `check_work_stat` 收尾无状态守卫：为"刚被 delete 的项目"推 err 告警；且与 `check_autoconf_stat` 的收尾不对称（违背 design doc 的同构声明） |
| 中低 | **F3** 手动 `annoeva run` 的状态契约：README 两处表述与实现矛盾，且恰好错在最常见的介入场景（err 项目手动重跑） |
| 低·1 行 | **F4** 未设 `busy_timeout`，写竞争立刻 `database is locked`（实证）；多写者已存在 |
| 低 | **F5** 全量系统性失败在 `stat` 上是绿灯（心跳只看时间，不看结果） |
| 低 | **F6** 残留 sign 的删除只捕 `FileNotFoundError`，`ESTALE/EROFS/EACCES` 会造成**假 done** |
| 低 | **F7** `stat` 默认视图静默截断，恰好把"刚 addproject、等上传"的项目藏起来 |
| 低 | **F8** `cron -m 2` 与扫描共用一把锁，月末清理可能整月跳过（两模式行集合本不相交） |
| 可选 | **F9** `stat -p` 缺两个值班第一问（跑了多久 / dirstat=N 到底缺什么） |

一句总评：**失败路径的设计已经成熟，剩下的风险不在"会不会卡死"，而在"卡住时值班能不能在一分钟内知道为什么"。** F1/F2/F5 是同一件事的三个面。

---

## 1. 审理范围与方法

不是按文件读，是按**值班的六级台阶**走一遍，每一级都问"和正在跑的扫描撞了会怎样"：

```
stat  →  stat -p X  →  rerun -p X  →  rerun -p X -a  →  delete + addproject  →  手动 run / 手动 autoconf
```

配套固定四个"坏日子"场景：目录被清、配额打满、节点重启、上一次尝试的残留物（sign/.o/.e/pid）。

**本文全部结论都有可复现实证**（脚本与输出见文末附录），不做纸面推演。

---

## 2. 逐条

### F1【中】启动失败 → 项目永久静默卡在 `pstat='-'`

**证据** `project.py:427-433`（`at_sh_v2`）、`project.py:185-190`（`autoconf_launch`）：

```python
except Exception:
    sqldb.update_tb_value_sql(self.proid, 'pstat', '-')   # 释放认领
    raise                                                 # 只到 cron 的 stdout
```

`dirstat` 一旦缓存为 `Y` 就不再复查（`project.py:103-104`），所以 `Analysis/` 被删、被挂成只读、或配额打满时，`open(wrapper_log, 'a')` 每轮都失败。实证（附录 A-1）：

```
Error processing project P1: [Errno 2] No such file or directory: '/tmp/.../Analysis/wrapper.log'
[('P1', '-', 'Y', None)]
```

**后果**：每 18 分钟重试、永远失败，而 `annoeva stat -p P1` 输出 `pstat: -  autoconf: Y`——与"下一轮即将启动"逐字相同。项目不会自愈，也不会发出任何信号（webhook 不参与），只有一个 cron 的 print。这是本次唯一"永久静默"的形态。

**修法**（约 6 行，不新增字段）：两处 `except` 里各加一条基础设施告警，复用现有 `notify_text_dedup` 通道（与 stall / cronnode / NFS 同类）：

```python
except Exception as e:
    sqldb.update_tb_value_sql(self.proid, 'pstat', '-')
    sqldb.conn.commit()
    notify_text_dedup(
        f"[annoeva 启动失败] host: {socket.gethostname()}\n"
        f"项目: {self.proid}\n目录: {self.workdir}\n{e}",
        f'{self.proid}:launch', 3600)
    raise
```

选 `notify_text_dedup` 而不是"写进 DB 某个字段喂 `stat`"的理由：**它是自重复的**——故障持续就每小时再响一次，不依赖值班恰好在看 `stat`；而加 `last_error` 列需要 schema 变更 + 展示 + 清理三处改动，换来的只是一次 `ssh`。

（`project.py` 需补 `import socket` 与 `from annoeva.notify import notify_text_dedup`；`autoconf_launch` 那一处的 key 用 `f'{self.proid}:launch'`，回退动作仍是把 `autoconf` 写回 `'N'`。）

**验收**
- `Analysis/` 不可写时跑一轮扫描：不抛出到 CLI，DB 停在 `pstat='-'`，`notify` 被调用一次；
- 同一小时内再跑两轮：`notify` 不再被调用（dedup 生效）；
- 改回可写后下一轮：正常启动，`pstat='run'`。

---

### F2【中】`check_work_stat` 的收尾无状态守卫 → 给刚删掉的项目推 err 告警

**证据** `project.py:446-451`：

```python
def _get_current_pstat(self, sqldb):
    row = ...fetchone()
    if row is None:
        return self.pstat          # 行已被删 → 返回内存里的旧 'run'，守卫放行
    return row[0]
```

随后 `project.py:527-536` 用**无条件** `update_tb_value_sql` 写 `err`，并**无条件** `notify_error`。实证（附录 A-2）：扫描已读到行 → 值班 `delete -p P1` → 扫描走到该项目：

```
row left: (0,)
alert fired: [('P1', 'scrna', '/tmp/...', 'work', '/tmp/.../work.sh.e')]
```

代码里那句注释"run -> err is by definition a transition"（`project.py:533`）在行被删的情况下不成立——而 `delete` 正是介入流程里唯一会删行的动作。

**这条同时是设计缺陷**：`docs/autoconf-worker-design.md` 声明"autoconf 状态更新与 work.sh 完全同构"，但实际：

| | autoconf | work.sh |
|---|---|---|
| 收尾 | `UPDATE ... WHERE proid=? AND autoconf='running'` + rowcount（`project.py:340-352`） | 无条件 `update` + 无条件 `notify`（`project.py:527-536`） |
| 结果 | 行没了 → rowcount 0 → 不告警 ✅ | 行没了 → 照样告警 ❌ |

同一个 5 秒宽限窗口里，`rerun` 的竞态也只被 `:515` 那一次复查挡住，之后到写库之间的几毫秒仍可能把 `err` 写回 `'-'`。

**修法**（照抄已有的 autoconf 实现，约 10 行）：

```python
def _finalize_pstat(self, sqldb, value, etime):
    sqldb.cur.execute(
        "UPDATE projects SET pstat = ?, etime = ? WHERE proid = ? AND pstat = 'run'",
        (value, etime, self.proid))
    changed = sqldb.cur.rowcount == 1
    sqldb.conn.commit()
    return changed
```

三处调用点一起收口：
1. `:521-536` 的终态判定（只有 `changed and value=='err'` 才 `notify_error`）；
2. `:505-511` 的 `sign → done` 提前返回分支（同样无条件写）；
3. `at_sh_v2` 的失败回退 `project.py:431`（无条件写 `'-'`，同一类）。

**验收**
- 取出行 → 删行 → `check_work_stat`：`notify_error` **未被调用**，无异常；
- 取出行 → `rerun` 置 `'-'` → `check_work_stat`：`pstat` 保持 `'-'`，不告警；
- 正常 run → err 路径仍恰发一次告警（现有用例不回归）。

---

### F3【中低】手动 `annoeva run` 的状态契约与 README 自相矛盾

**证据** README 两句话互相打架，且第一句与实现不符：

- `README.md:105` "**无论项目状态如何，都会记录执行结果**" —— 不成立。收尾是 `WHERE proid=? AND pstat='run' AND pid=?`（`update_db.py:559-563`，pid 必须是 wrapper 自己）；
- `README.md:94` "0 = done（**或锁被占用、未执行任何操作**）；外部调度器可依赖 `annoeva run ... && next-step`" —— exit 0 不保证跑过，这个例子是错的。

**真实场景（就是介入流程本身）**：pipeline 失败 → `pstat='err'` → 值班修好后手动 `annoeva run -p X -w ...` → 跑成功 → `stat` 还是 `err`。而且 `err` 项目**根本不在扫描范围**（`update_db.py:123-126` 只取 `pstat IN ('run','-')`），所以连 `check_work_stat` 的 sign 兜底都不会来救——这一单永远不会落库。第二天值班会认为"没跑过"。

**修法**（不写状态，只把真相说出来）：
- README 改两处：删掉"无论项目状态如何"，退出码那句改为"0 = 没有失败（含锁被占用、未执行）；**不保证本次跑过**"；
- `_execute_run` 在 `finalized == False` 时打一行：

```python
if not finalized:
    print(f"注意: 本次为手动执行，未写入项目状态（当前 pstat 未变更）；"
          f"如需正式重跑请 annoeva rerun -p {projectid}")
```

**不要**让手动 run 去写 `done`——那会让"err 需要人工确认"的语义失效，也会与 `pid` 归属守卫打架。

**验收**：对一个 `pstat='err'` 的项目手动 `annoeva run` 成功，输出包含"未写入项目状态"，DB 不变。

---

### F4【低·1 行】未设 `busy_timeout`，写竞争立刻失败

**证据** `database.py:34-39` 只设了 `journal_mode=WAL`。实证（附录 A-3）：第二个写者立刻抛 `database is locked`（WAL 下写者互斥，SQLite 默认 `busy_timeout=0`）。

现有并发写者有四个：cron 扫描、run wrapper 收尾、autoconf worker 的 `conf_pid`/收尾、人工 CLI。

**后果（如实评估，不夸大）**：**不会破坏状态机**，每条路径都有下一轮收敛；代价是延迟 + 两类难看的瞬态：
- `pstat='run'` + 死 pid 的假象（≥1 个周期）；
- worker 写 `conf_pid` 撞锁被 traceback 打死 → 下一轮判 `err` 并告警，而 `.e` 里是**上一次**的根因（又一条"告警内容指向别的事"）。

**修法**：

```python
self.conn = sqlite3.connect(...)
self.conn.execute('PRAGMA journal_mode=WAL')
self.conn.execute('PRAGMA busy_timeout=5000')   # 新增
```

**验收**：两个连接，A 持写事务，B 写 → B 不抛异常（等待后成功）；A 立即释放时 B 在 <100ms 内返回。

---

### F5【低】全量系统性失败在 `stat` 上是绿灯

**证据** `update_db.py:149-151` 的 per-project 兜底：

```python
except Exception as e:
    print(f"Error processing project {row['proid']}: {str(e)}")
    continue
```

心跳照常写 `pass_end`（`update_db.py:152-163`），`_warn_stale_scan` 只看**时间**（`update_db.py:616-634`）。于是每个项目都抛异常的一轮，`stat` 显示：

```
最后扫描: 1 分钟前 | 40 个项目 | 0.3s
```

一次 schema / 依赖类回归就能让整队静默停摆，唯一线索是"扫描快得可疑"。

**修法**（约 8 行，正是 D8 那个模式的延伸——把已经采到的东西接到值班每天看的输出上）：

```python
errors = 0
...
except Exception as e:
    errors += 1
    print(...)
hb.update({'projects': ..., 'seconds': ..., 'errors': errors})
```

`_warn_stale_scan` 里 `errors > 0` 时红字输出。**不引入外部监控服务。**

**验收**：让 `from_series` 对每一行抛异常跑一轮，`stat` 输出含 `errors: N` 且为红色；正常轮次不出现该字样。

---

### F6【低】残留 sign 的删除只捕 `FileNotFoundError`

**证据** `update_db.py:380-385`（`rerun`）、`update_db.py:526-531`（`_execute_run`）：

```python
try:
    os.remove(f'{worksh}.sign')
except FileNotFoundError:
    pass
```

NFS 上 `ESTALE`、只读挂载 `EROFS`、权限 `EACCES` 都以 `OSError` 抛出。

- 在 `_execute_run` 里它发生在 Popen **之前** → wrapper 带 traceback 死掉、**旧 sign 保留** → 下一轮 `check_work_stat` 见 sign 就判 `done`。假成功是这套系统里最贵的一种错误。
- 在 `rerun` 里则半途中止（DB 未改，安全），但值班拿到一个裸 traceback。

**修法**：`except FileNotFoundError` → `except OSError`；`_execute_run` 里删不掉 sign 就**不跑**，直接按 `err` 收尾（无法证伪就不要声称成功）。

**验收**：monkeypatch `os.remove` 抛 `OSError(ESTALE)` → `pstat='err'`，`done` 不出现。

---

### F7【低】`stat` 默认视图静默截断，恰好藏掉新项目

**证据** `update_db.py:708-709`。实证（附录 A-4）：35 个近期项目 + 1 个刚 `addproject`、等上传 info.xlsx 的项目 → 默认 `stat` 里**看不到** `NEWP`，没有任何提示。`>30` 的门槛在真实规模里很快跨过，而"我加了项目怎么不在列表里"是最常见的问询。

**修法**（2 行，不动过滤逻辑）：

```python
hidden = before_filter - df.shape[0]
...
if hidden:
    print(f"（已隐藏 {hidden} 个未上传信息表的项目；annoeva stat -a 查看全部）")
```

**验收**：构造 >30 行 + 一个 `info='N'`，输出含"已隐藏 1 个"。

---

### F8【低】`cron -m 2` 与扫描共用一把锁 → 月末清理可能整月跳过

**证据** `update_db.py:253-261`：抢锁失败只 `print + return`（exit 0），无重试、无告警。

两个模式的**行集合本不相交**（mode1: `run`/`-`；mode2: `done`/`err`），共用 `cron_lock` 只为 SQLite 写入串行化。03:07 撞上一次慢扫描（>7 分钟，项目多时可能）或任何人工 `cron -m 1` → 清理被推迟**一个月**，且日志里只有一行英文。

**修法（二选一，别加新机制）**
- a) mode 2 不再持扫描锁：行集合不相交，`DELETE` 与扫描的 `UPDATE` 由 SQLite 串行化（此方案依赖 F4 的 `busy_timeout`，否则退化成 `database is locked` → exit 1）；
- b) 保留锁，contention 时 `time.sleep(60)` 重试一次，仍失败则 `sys.exit(1)`（至少 cron 日志里是非零）。

推荐 a：删代码，不是加代码。

**验收**：手工持有 `cron.lock` 时执行 `cron -m 2`，过期项目仍被归档删除（方案 a）。

---

### F9【可选】`stat -p` 缺两个值班第一问

`update_db.py:673-690` 的详情视图不含 `stime/etime`（"跑了多久"），`dirstat/info/data=N` 时不给原因（哪个子目录缺、`info.xlsx`/`GO.sign` 在不在）。这两条都是 3 行级别、能省一次 `ssh`：

```
pstat: run  autoconf: Y   stime: 2026-12-08 09:12:00 (已运行 5h12m)
dirstat: N（缺: /data/P1/info, /data/P1/Filter）
```

`pid` 是否存活建议**不做**——`ps -p` 就在手边。

---

## 3. 复验：确认无问题的部分

为避免只报坏消息误导裁定，以下逐条构造场景打过，结论成立：

| 机制 | 位置 | 结论 |
|---|---|---|
| 执行者身份三级匹配（token / basename / realpath+cwd） | `_utils.py:231-310` | ✅ `vim/tail/grep` 不在形状内；shebang 与 `-m` 两种真实 argv 都命中 |
| kill 前 TOCTOU 二次校验 + 组杀只对 session leader | `_utils.py:374-418` | ✅ 非 leader 走 psutil 树；D 状态残余有 `E9` 的已知边界 |
| 钩子 pid 用空串而非 `0` | `update_db.py:360-366`、`database.py:236-239` | ✅ `kill 0` 语义坑已封 |
| 三态 kill（`KILLED/NOT_RUNNING/FAILED`） | `_utils.py:365-440` | ✅ 重启后 pid 复用不再让 delete/rerun 永久拒绝 |
| `rerun` 清理 `conf_pid` / 被杀的 worker 不污染 autoconf | `update_db.py:393-402` | ✅ 8eb5ff0 的修法正确 |
| D11 执行前删 sign | `update_db.py:527-531` | ✅ 只要删除成功就没问题（删除失败见 F6） |
| `--retry` 只在先前态为 `err` 时传递 | `project.py:174`、`update_db.py:468` | ✅ 首次失败恒通知 |
| autoconf 日志轮转的槽位语义（拒绝路径零副作用） | `project.py:366-390` | ✅ `glob(autoconf_*.e)==[]` 成立 |
| 原子写（`generate_shell` / `decorate_shell` / 心跳 / dedup / pautoconf） | 各自 | ✅ |
| `crontab` 读失败零修改、备份非空 | `conf.py:79-184` | ✅ |

---

## 4. 明确不做（避免为 imagined scale 改架构）

| 提案 | 裁定 | 理由 |
|---|---|---|
| 进程表索引 / 两阶段宽限（C12/C13） | 继续缓行 | `stat` 现在有 `seconds/projects` 数据；我按 50 项目量级估过，没有新证据推翻前次裁定 |
| autoconf 重试上限 / 给 `stat` 加 `last_error` 列 | 不做 | 与"err 自愈、值班零操作"的既定工作流冲突；F1 的 dedup 告警已覆盖可见性 |
| "`pstat='-'` 超过 N 小时告警"看门狗 | **不做** | 这是 F1 的替代品，不是补充；F1 修好后该状态有明确原因，再加一层只会掩盖它 |
| 收窄去重窗口 / 取消去重 | 不做 | 前次裁定的 24h + 状态跃迁清 key 语义正确 |
| claim 与 pid 写入合并成事务（C14） | 不做 | 秒级窗口下轮收敛；改造收益不抵 churn |
| 给 scan 加并发 / 线程池 | 不做 | 单点慢只能延迟一个周期，且会破坏"逐阶段心跳定位卡点"的诊断能力 |
| 外部监控 / dead-man's switch | 不做 | 属集群监控体系职责 |

---

## 5. 落地批次建议

| 批次 | 内容 | 规模 |
|---|---|---|
| **2.2.5**（代码，互不耦合） | F1 启动失败告警 + F2 条件收尾 + F4 `busy_timeout` + F6 `OSError` | ~25 行 + 4 条用例 |
| **2.2.5**（文档同批） | F3 README 两处 + 未 finalize 提示；F7 一行脚注 | ~5 行 |
| **待裁定** | F5 心跳 `errors`、F8 mode 2 锁、F9 `stat -p` 两个字段 | 不影响正确性，只影响"发现问题的速度" |

F2 的用例建议直接写死这次的实证形状（先取行、再删行、再 `check_work_stat`，断言 `notify_error` 未被调用）——它是唯一一条"会在介入时刻主动说谎"的缺陷。

---

## 6. 合并未修清单（前四轮遗留，便于一次收口）

| 来源 | 项 | 状态 |
|---|---|---|
| C12/C13 | 进程表索引、两阶段宽限 | 继续缓行，等 `stat` 的 `seconds/projects` 数据说话（触发建议：扫描持续 >180s 或项目数 >50） |
| C14 | claim 与 pid 写入非原子 | 裁定不做（见 §4） |
| E9 | SIGKILL 后未再 `killpg(0)` 确认 | 保持现状：僵尸成员会让检查恒真，收益为零；已写入 §3 的"已知边界" |
| 旧项 | `crontab -` 的 BSD/BusyBox 兼容 | 不修：部署域为 Linux 集群，cronie/BusyBox/macOS 均接受 `-` |
| 旧项 | `_execute_run` 退出码恒 0 | 已于 2.2.1 修正（本文 F3 只修它的**语义描述**） |

---

## 附：本轮实证

### A-1 F1：`Analysis/` 消失后静默卡在 `'-'`

```python
# 前置：addproject('P1') + dirstat/info/data/autoconf 全置 'Y'，然后 rmtree(f'{wd}/Analysis')
update_projects_status()
```
```
Error processing project P1: [Errno 2] No such file or directory: '/tmp/tmplh4qf74l/Analysis/wrapper.log'
[('P1', '-', 'Y', None)]
wrapper.log exists: False
```

### A-2 F2：删行后仍推 err 告警

```python
row = pd.read_sql("select * from projects where proid='P1'", con=tb.conn).iloc[0]
pro = Project.from_series(row)                     # 扫描已读到行
tb.cur.execute("delete from projects where proid='P1'"); tb.conn.commit()   # 值班 delete
P.notify_error = lambda *a, **k: sent.append(a)    # 拦截
pro.check_work_stat(tb)
```
```
row left: (0,)
alert fired: [('P1', 'scrna', '/tmp/tmptl1pdi6i', 'work', '/tmp/tmptl1pdi6i/Analysis/work.sh.e')]
```

### A-3 F4：写竞争立刻失败

```python
c1 = sqlite3.connect(p); c1.execute('PRAGMA journal_mode=WAL')
c1.execute('create table t(a)'); c1.commit()
c2 = sqlite3.connect(p)
c1.execute('begin immediate'); c1.execute('insert into t values(1)')
c2.execute('insert into t values(2)'); c2.commit()      # ← 无 busy_timeout
```
```
OperationalError: database is locked          # 立即失败，不是等待
```

### A-4 F7：`stat` 静默隐藏新项目

```
35 × done(etime=2026-12-09) + NEWP(dirstat=N, info=N, pstat='-')
$ annoeva stat        # 只有 FIN0..FIN34，NEWP 不出现，无提示
```

### A-5 对照（正常路径，证明不是普遍问题）

```
Analysis/ 存在但 Analysis/work.sh 不存在：
  20s 后 → pstat='err'，work.sh.e = "/bin/bash: .../work.sh: 没有那个文件或目录" ✅
  （说明 F1 只在"连 wrapper.log 都写不了"时发生，范围有限但后果是静默）
```
