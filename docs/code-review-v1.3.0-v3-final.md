# annoeva 审查结论 v3-final（v1.3.0 基线 · 实施基线版）

- 日期：2026-12-09
- 基线：v1.3.0（commit `765fee0`）
- 文档链：`code-review-v1.3.0.md`（v1 发现）→ `code-review-v1.3.0-v2.md`（v2 取证修订）→ `code-review-v1.3.0-v2-response.md`（v3 作者复核 + R1–R6）→ **本文（合并裁定，唯一实施依据）**
- 本文性质：**不是评审意见，是实施基线。**每条含最终方案与验收条件；R1–R6 已裁定并入对应条目；v2/v3 未覆盖的 3 处安全缺口已补入（R5 组 leader 校验、R6 crontab 迁移、R3 时间源）。
- 状态：待开工。第一批完成后即可发 `1.3.1` 止血，不必等全量。
- 测试基线：44 passed（Python 3.12.10）；**无测试 CI**（B16）

严重度：`高` 误杀/停摆/静默错数据 · `中` 现实可触发的失效 · `低` 体验与缺口 · `设计` 需集群约定或产品决策

---

## 0. 裁决总表

| 条目 | 严重度 | 真实 | 批次 | 最终处置要点 | v3 后变化 |
|---|---|---|---|---|---|
| B1 workdir 未规范化 | 高 | ✅ | 一 | insert 单点归一 + 拒绝重复 workdir + `chdir`→`cwd=` | 补重复 workdir 校验 |
| B2 proid 裸崩 | 中 | ✅ | 二 | `-p required` + 友好提示 | — |
| B3 autoconf 无超时 | 高 | ✅ | 一 | timeout 10min + 收尸 + 心跳告警 | 心跳改逐项目刷新（R2） |
| B4 `path()` 3.13 移除 | 低 | ❌ 无此问题 | 三 | 仅删调试 print；`files()` 可选 | 维持推翻 |
| B4a 写 site-packages | 设计 | ✅ | 三 | 改写用户级 yaml | — |
| B5 NFS 可靠性 | 设计 | ⚠️ | 三 | `ANNOEVA_HOME` + NFS 警告 + cronnode 限 cron | 需 B17 先行 |
| B6 子串误判/误杀 | 高 | ✅ | 一 | token 相等 + basename 预筛 + realpath 归一 | 补预筛层、补 AccessDenied |
| B7 路径含空格 | 中 | ✅ | 二 | `shlex.split` → `shlex.join` | 不禁止复合命令 |
| B8 SGE 孤儿 | 设计 | ✅ | 三 | 进程组 + kill_hook；kill 顺序修正 | **补组 leader 校验（见 §2.1）** |
| B9 无执行前认领 | 中 | ✅ | 三 | flock（本地盘）+ `--force` | 锁位置改本地（R1） |
| B10 stat 裸崩 | 低 | ✅ | 二 | 空结果 + 3 处 finally | 范围扩大 |
| B11 cron -m 2 | 低 | ✅ | 三 | Python 侧 cutoff + CSV 归档 | **弃 SQL 时间函数（见 §2.2）** |
| B12 get_annoeva_path | 中 | ✅ | 二 | 拆 argv / crontab 两函数 | **补 add_cron 迁移（见 §2.3）** |
| B13 首次 addproject 无表 | 高 | ✅ | 一 | `__post_init__` 建表 | — |
| B14 文档 Info/info | 中 | ✅ | 一 | 文档修正 + 探测诊断 | — |
| B15 wrapper 丢 DEVNULL | 中 | ✅ | 二 | 写 wrapper.log | — |
| B16 无测试 CI | 中 | ✅ | 二 | test.yml 矩阵 3.8/3.12/3.13 | — |
| B17 路径常量 5 处 | 低 | ✅ | 三 | 新建 `paths.py` | B5/B9 前置 |
| B18 data 的 err 落空 | 低 | ✅ | 三 | 语义补齐或删文档 + 变更才写 | — |

---

## 1. 实施条目

### 阶段一：addproject

#### B1 · workdir 未规范化【高】

- 位置：`db/database.py::insert_tb_sql`、`scripts/eva.py::addproject_cli`、`db/project.py:265`/`:307`

**核实**：`insert_tb_sql('P1','scrna','./relproj')` → DB 存 `('./P1', './relproj')` 原样。`docs/快速开始.rst:26` 官方示例即 `-d project`。后果链：`os.chdir('./relproj/Analysis')` → wrapper 继承 cwd → `run()` 打开 `./relproj/Analysis/work.sh.o` 落到 `$HOME/relproj/Analysis/relproj/Analysis/` → `FileNotFoundError` → wrapper stderr 进 DEVNULL（B15）→ `pstat=err` + 零日志。

**方案**：
1. `insert_tb_sql` 单点归一：`workdir = os.path.abspath(os.path.expanduser(workdir))`（唯一 INSERT 入口，绕过 CLI 也写不进脏数据）。
2. `addproject` 校验目录存在，不存在则拒绝——把打错的路径拦在入库，不等 18 分钟。
3. **新增**：归一化后查重 workdir，已存在则拒绝（"该目录已由项目 X 监控"）。这是 B9 跨 proid 并发写同一 Analysis 的唯一堵口。
4. `at_sh_v2:307` 的 `os.chdir` → `Popen(command, cwd=f'{workdir}/{analysis_dir}')`（**行为等价**：子进程 cwd 不变）。`at_sh:265` 同款一行，该函数已是死代码（全仓仅剩定义），**整函数删除**，避免后人复制。
5. 存量数据：只做 `annoeva doctor` 列出非绝对 workdir 的候选清单 + 建议值，**不自动迁移**（相对路径入库时已丢失当时的 cwd，代码无法自证基准）。

**验收**：相对路径入库后为绝对路径；不存在目录被拒；重复 workdir 被拒；连续扫描两个项目（其一触发 launch）后 cwd 未污染；`doctor` 列出存量可疑项。

#### B2 · projectid 可为 None / 重复裸崩【中】

**核实**：`NOT NULL constraint failed: projects.proid` / `UNIQUE constraint failed: projects.proid`，均以裸 traceback 收场。

**方案**：`-p` 改 `required=True`；INSERT 前查重或捕获 `IntegrityError`，输出"项目 X 已存在，如需重跑请用 `annoeva rerun -p X`"。（该提示依赖 B13 先落地。）

**验收**：缺参报 click 标准错误；重复添加输出中文提示且无 traceback。

#### B13 · 首次 addproject 直接失败（无表）【高】

**核实**：`HOME=/tmp/fresh annoeva addproject ...` → `Failed to add project: no such table: projects`。`__post_init__` 只 `makedirs`；建表只发生在 `personal_config()`，而它仅由 `annoeva conf` 调用（`eva.py:170`），`main()` 里的自动调用被注释（`eva.py:52`）。

**方案**：`SQLiteDB.__post_init__` 在 `self.cur` 就绪后调用幂等的 `self.crt_tb_sql()`，消除"库在表不在"的中间态；`personal_config` 的建表退化为冗余保险。

**验收**：全新 `HOME` 下 `addproject → cron -m 1 → stat` 一次跑通，无需先 `conf`。

#### B14 · 官方文档 `Info` 大写 vs 代码 `info` 小写【中】

**核实**：`快速开始.rst:20` `mkdir -p project/{Analysis,Info,Filter}`、`:29`"放入 Info 目录"；`project.py:94` 查 `{workdir}/info`。Linux 上 `dirstat` 永远 `N`，项目永久停在 `-` 且无提示。同文档还有不存在的 `annoeva start`。

**方案**：①文档统一 `info`（连带核对 `状态监控.rst`/`配置指南.rst`）；②删除/更正 `annoeva start`（实际入口是 cron 自动启动，或 `rerun`）；③`check_dirstat` 打印实际探测的三处路径，把"卡在 `-`"变成可诊断信息。

**验收**：照文档从零操作可走到 `done`；`dirstat=N` 时 `stat -p` 或日志能看到缺失的具体子目录。

---

### 阶段二：cron 扫描

#### B3 · autoconf 在 cron 进程内同步执行且无超时【高】

- 位置：`db/project.py:195-196`

**核实**：`tss.communicate()` 无 timeout，调用链在 `cron_lock()` 内 → 挂死即持有 cron 锁，后续每 18 分钟全部 skip，webhook 只在状态跃迁时发 → 静默停摆。`autoconf_exe` 排在 `at_sh_v2` 之前，会阻塞其自身**及之后所有项目**。

**边界**：timeout 只救"子进程挂死"。挂死点若在 `open(conf_stdout,'w')` / `os.path.isfile()` 这类打在失联 NFS 上的系统调用（D 状态不可中断），timeout 无效——故必须有心跳兜底，最终解见第四批。

**方案**：
1. `communicate(timeout=CONF_TIMEOUT_SECONDS)` → 超时 `kill_process_tree(tss.pid)` → **再 `communicate()` 收尸**（否则僵尸残留）→ 判 `autoconf='err'`，复用现有跃迁告警闭环。
2. 默认 **600 秒**（"正常耗时的数倍"而非"最坏情况"），可配置 `autoconf_timeout_seconds`，同时保留模块常量便于单测 monkeypatch。
3. 心跳（R2 裁定后）：扫描循环内**每处理完一个项目**刷新 `ANNOEVA_HOME/last_scan`，内容 `{ts, proid, phase}`（phase ∈ dirstat/info/data/autoconf/launch/stat）。`cron -m 1` 抢锁失败时读心跳：年龄 > `autoconf_timeout + WORK_STAT_FINALIZE_GRACE_SECONDS + 余量`（默认 15 分钟）→ 告警"疑似停摆，最后停在项目 X / 阶段 Y"。告警自身去重：`last_alert` 与心跳同域存放，1 小时内不重发（否则停摆期间每 18 分钟一条，重演 autoconf 重试轰炸）。
4. 前置重构：新增 `notify_text(text)`，由 `notify_error` 内部调用；停摆告警没有项目形状，不得用 `'?'` 占位污染现有报文格式。

**验收**：`sleep` 脚本 + 极短 timeout → 判 err、进程树清理、无僵尸、扫描继续；正常长扫描（多项目 + 多次 5 秒宽限）不误报停摆；人为卡死 → 一次告警且 1 小时内不重复。

#### B4 · `importlib.resources.path` 在 3.13+ 已移除【结论推翻 → 低】

**核实**（v2/v3 双方独立复测一致）：`path.__module__` 在 3.12 为 `_legacy`、3.13/3.14 为 `_functional`，**三版本均可用且无警告**。3.13 移除的是废弃的 `_legacy` 模块，`path()` 已重新实现为 `as_file(_get_resource(...))` 并撤销弃用。

同时 v1 方案自身有新坑：`files()` 是 3.9+，而 `pyproject.toml` 声明 `>=3.8.1`；3.8 实测 `hasattr(files) == False`。

**方案（低优先清理，与版本升级解耦）**：
1. 删除 `conf.py:112` 的 `print(importlib.resources.path(...), 11111)`（唯一确定成立的部分）。
2. 读取侧如需现代化：`files("annoeva.config").joinpath("evaconf.yaml").read_text()`，**不要用 `as_file` 去读**（非文件系统 loader 下会产出临时副本）。同时抬下限至 `>=3.9` 或加 `importlib_resources` 回退。
3. `eva.py::conf_cli` 的路径打印同理。

#### B4a · pautoconf 写 site-packages【设计】

**核实**：普通用户 `PermissionError`（已捕获但只打印）；root 安装则升级即丢；多用户互相覆盖。

**方案**：`add_config_autoconf` 改写 `~/.annoeva/annoeva.yaml`（`get_config_autoconf` 已优先读用户级，读写对称）；包内 `evaconf.yaml` 降为只读默认值；`pautoconf` 打印实际写入路径。

#### B5 · DB 与 flock 位于 NFS home【设计】

**核实**：`PRAGMA journal_mode=WAL`（`database.py:37`）依赖 `-shm` 共享内存，SQLite 官方明确不适用网络文件系统 —— 成立。**论据修正**：Linux 2.6.12+ 在 NFS 上用 fcntl 字节锁模拟 `flock()`，v3/v4 均可用，真实风险是锁服务无响应时**挂死持锁进程**（回到 B3 的 D 状态问题），而非语义不支持。`cronnode` 校验只在 `annoeva conf` 触发（`eva.py:170`），`main()` 的自动注册已注释 → 第二节点手动 `cron -m 1` 无拦截。

**方案（需决策）**：①`ANNOEVA_HOME` 支持（默认 `~/.annoeva`），文档建议指向节点本地盘；②启动探测 NFS 并打印醒目警告；③`cronnode` 校验从 `conf` 扩到每次 `cron`——**只拦 cron，不拦人工 `stat`/`rerun`/`delete`**（后者是故障逃生门）。**前置：B17。**

---

### 阶段三：运行与监控

#### B6 · worksh 子串匹配导致误判与误杀【高】

- 位置：`db/project.py:345`（`_process_matches_worksh`）、`:355`（`_find_running_worksh_pid`）、`_utils.py:211`（`kill_worksh_tree._matches_cmd`）

**核实**（真机复现）：`tail -f work.sh.e` → `_process_matches_worksh` 返回 True、`_find_running_worksh_pid` 返回其 pid（会被写回 DB）、`kill_worksh_tree` 成功把它 SIGTERM。危害：①项目被永久判"仍在运行"，既不判 err 也不发 webhook（卡住时长 = tail 存活时长）；②此状态下 `rerun`/`delete` 杀掉 tail，`vim .../work.sh` 同样命中（丢未保存修改）；③v1.3.0 刚加的 pid 复用防护形同虚设。

**方案**：
1. 抽出 `_utils.process_matches_worksh(pid_or_cmdline, worksh)` 单一实现，三处调用统一。
2. **三级匹配**（性能与正确性兼顾）：
   - L1 纯 token 相等（零系统调用）：`any(arg == worksh or arg == worksh_abs for arg in cmdline)`；
   - L2 **basename 预筛**：`os.path.basename(arg) == basename(worksh)` 才继续（全表扫描时把 L3 的调用量压 1–2 个数量级）；
   - L3 realpath 归一：`realpath(arg)`（相对路径则先 `realpath(os.path.join(proc.cwd(), arg))`）与 `realpath(worksh)` 比对。**`proc.cwd()` 的 `AccessDenied`/`NoSuchProcess`/`ZombieProcess` 必须包裹并保守返回 False**。
3. **删除 v1 的"前置依赖"**：DB 记录的是 wrapper pid（`annoeva run -p X -w <worksh>`，worksh 本就是独立 token）；`sh -c` 的子进程实测为 `['/bin/sh', '<worksh>']` 亦可命中。B6 不依赖 `run()` 改造，可独立上线。
4. **真正的顺序依赖是 B1 → B6**：`abspath(worksh)` 在相对 workdir 下会按 cron cwd 解析，永远失配。
5. `AccessDenied → return psutil.pid_exists(pid)` 后门改为 False（pid 复用时误判"仍在运行"）；三处统一后行为一致。
6. 可选加固：记录/比对 `proc.create_time()` 与 `stime`，比命令行更强的防复用证明。

**验收**：`tail -f work.sh.e`、argv 含该路径的 `python -c` 进程 → 不命中、DB pid 不改写、拒杀；真实 wrapper、`['/bin/sh', worksh]`、相对路径 invocation（L3）→ 命中；全表扫描（≥300 进程）时 L3 调用次数符合预期。

---

### 阶段四：收尾与人工操作

#### B9 · 手动 `annoeva run` 无执行前认领【中】

**核实**：`run()` 无前置校验；且开篇 `open(f'{worksh}.o', "w")` 会用 `"w"` **截断在跑任务的日志**（v1 遗漏）。

**方案（R1 裁定后）**：
1. `run()` 启动前对 **`ANNOEVA_HOME/locks/<proid>.lock`**（本地盘，与 `cron.lock` 同域）取非阻塞 flock：抢不到 → 打印"该项目正在执行（见 `annoeva stat -p`），如确需强制执行请加 `--force`"并退出。
2. **不放在 `{workdir}/Analysis/`**：workdir 在集群上几乎必为 NFS，B5 已论证 NFS 锁挂起会阻塞持锁进程，`LOCK_NB` 也救不了 hard-mount——那等于把 B3 搬进 `run()`。
3. 代价与声明：跨节点手动 run 不互斥（与 B5 cronnode 决策一致，文档标注）；锁文件按 `proid` 命名以便人工排查，**同一 workdir 挂两个 proid 的场景由 B1 的重复校验堵住**。
4. `--force` 跳过校验，允许截断 `.o/.e`，文档标注风险。
5. DB 的 `pstat/pid` 继续只承担"报告状态"，不承担互斥职责（与 `claim_tb_value_sql` 语义不冲突）。
6. 依赖 B17 先行（锁目录来自 `paths.py`）。

**验收**：并发两个 `annoeva run`，第二个被拒且不动 `.o/.e`；`--force` 放行；进程被杀后锁自动释放（无陈旧锁）；cron 正常链路回归。

#### B10 · stat -p 未知项目裸崩【低】

**核实**：`IndexError: single positional indexer is out-of-bounds`。同类：`addproject`/`dele`/`stat` 三处 `finally: tbj.close_db()` 在 `SQLiteDB()` 构造抛错时 `tbj` 未绑定 → `NameError` **掩盖原始异常**。

**方案**：空结果打印 `Project X not found`；`worksh` 为 NULL 时显示默认路径而非 `None.e`；三处改 `tbj = None` + `finally: if tbj: tbj.close_db()`；修 docstring 笔误 `Args:∂`。

#### B11 · cron -m 2 清理未实现【低】

**核实**：mode 2 仅 `pass`，而 `add_cron` 已按月注册。

**方案（R3 裁定后，弃 SQL 时间函数）**：
1. cutoff 在 **Python 侧**算：`cutoff = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')`，SQL 用 `etime < ?`。
   理由：`etime` 由 `datetime.now()`（本地时间）写入，而 `datetime('now')` 是 **UTC**（实测差 8 小时）；`datetime('now','localtime')` 取进程 TZ，cron 与人工 CLI 的 `TZ` 不同则不可复现、无法写单测。Python 侧同钟读回，TZ 问题从根上消失。
2. 守卫：`pstat IN ('done','err') AND etime IS NOT NULL AND etime <> ''`（空串字典序小于任何日期串，不守卫会误删）。
3. 删除前导出 CSV 到 `ANNOEVA_HOME/archive/`；整个清理纳入 `cron_lock`。
4. `done`/`err` 同等 30 天。

**验收**：`etime = now-30d+1h`（本地）**不删**、`now-30d-1h` 删；空串/NULL 不删；归档文件行数与删除数一致；清理与 cron -m 1 并发时互斥。

---

### 补遗：阶段三/四与跨域条目（B7 / B8 / B12 / B15 / B16 / B17 / B18）

#### B7 · 路径含空格全链路断裂【中】

**核实**：`generate_shell` 的 content、`.sign` 路径拼接、`update_db.py:252` 的 `sh {worksh}` 均未引号化（`at_sh_v2` 的列表形式本身安全）。

**方案**：配置值 `shlex.split()` 解析为 argv，命令行用 `shlex.join([*prog_argv, '-in', analysis_path, '-t', ptype])` 重建；`generate_shell`/`decorate_shell` 里 `> {shell}.sign` 同样 `shlex.quote`。**不采用** v1 的"约定单一可执行文件 / 文档禁止复合命令"——那会破坏现有测试里的 `sh /path/prog.sh` 用法。

**验收**：含空格 `tmp_path` 的端到端 autoconf + work.sh 全链路通过。

#### B8 · SGE 集群作业孤儿【设计】

**核实**：`kill_process_tree` 仅遍历本地 psutil 树。

**方案**：
1. 地基：`at_sh_v2` 的 Popen 加 `start_new_session=True`（**仅此处**，见 §2.1）；kill 优先 killpg，条件与顺序按 §2.1。
2. per-ptype `kill_hook`（先钩子后本地 kill，入参 proid/workdir/pid，核心不感知调度器）。
3. 钩子失败语义：**打印警告 + 继续本地 kill**（本地 wrapper 不清会卡 run，代价大于调度器残留）。
4. 顺手修正 kill 顺序：`delete_project` 当前先删 DB 行再 kill，kill 失败即留下"无主运行中任务"→ 改为**先 kill 再删行**，kill 失败则中止删除并提示。

**验收**：钩子调用顺序与入参单测；旧 wrapper（pgid≠pid）走 psutil 路径而非 killpg（关键回归项）；kill 失败时项目仍在 DB 中。

#### B12 · get_annoeva_path 对安装布局脆弱【中】

**核实**：`get_annoeva_path()` 在未安装态返回 `'路径未找到'`（实测 `exists: False`），被三处当命令用。`dist.locate_file("").parent.parent.parent/'bin'` 在 venv/conda/pipx/`--user` 下**恰好**都成立（都遵循 `<prefix>/lib/pythonX.Y/site-packages`），纯属巧合。

**方案（拆两函数）**：
1. `get_annoeva_argv() -> list[str]`（执行用）：首选 `[sys.executable, '-m', 'annoeva.scripts.eva']`（实测 `version`/`--help` 正常，`__main__` 已存在）；次选 `[shutil.which('annoeva')]`。绑定"当前运行解释器"，不会在 conda base/venv 混装时挑错环境。
2. `get_annoeva_cron_cmd() -> str`（crontab 用）：首选 `shutil.which('annoeva')`，fallback `shlex.join(sys.executable + ['-m','annoeva.scripts.eva'])`（`sys.executable` 含空格时 `shlex.join` 必需，见 §2.3）。
3. 彻底失败**抛明确异常**，不返回中文占位串。
4. 调用点改造：`autoconf_exe`（`shlex.join`）、`at_sh_v2`（列表拼接）、`add_cron`（§2.3 的标记 + 替换重写）。

**验收**：which 命中/未命中、`-m` 冒烟；未安装态抛异常而非写占位串；`conf` 重复执行不产生重复 crontab 行（含老版本 `annoeva cron` 行被原地替换）。

#### B15 · wrapper 输出丢 DEVNULL，异常零诊断【中】

**核实**：`project.py:308` `stdout=DEVNULL, stderr=DEVNULL`。B1/B12 的异常因此全部无声：只留 `pstat=err` + 空 `.e`。

**方案**：重定向到 `{analysis_dir}/wrapper.log`（追加 + 大小上限，复用 `AUTOCONF_LOG_HISTORY` 的轮转思路）；或在出错时把 traceback 写入 `{worksh}.e` 头部（注意不与 pipeline 自身 stderr 互相覆盖）。**应在 B1/B12 之后立即跟上**，否则下一个未预见的异常依旧静默。

**验收**：构造 wrapper 侧异常（如 worksh 不可写）→ `wrapper.log` 含 traceback；正常路径 `wrapper.log` 不增长或无内容。

#### B16 · 无测试 CI【中】

**核实**：`.github/workflows/` 仅 release（构建 + PyPI 发布），无任何 pytest 工作流。"44 passed"只是本机事实；`>=3.8.1,<4.0` 无版本被实际验证——B4 的误判（断言 3.13 移除，一行实测即可推翻）正是此缺口的产物。

**方案**：新增 `test.yml`（push/PR，pytest）；矩阵 `3.8`（守声明下限）、`3.12`、`3.13`（验证 `files()` 迁移若采用必须抬下限）。可用 `uv` 缩短矩阵耗时。

**验收**：PR 上三版本全绿；故意破坏（如恢复 `path()` 误用断言）能红。

#### B17 · 路径常量 5 处重复【低】

**核实**：`update_db.DB_PATH`/`LOCK_PATH`、`conf.DB_PATH`/`DB_DIR`、`eva.DB_DIR`、`notify.CONF_PATH` —— 4 文件 5 常量各自 `Path.home()/'.annoeva'`。

**方案**：新增 `annoeva/paths.py`：`ANNOEVA_HOME`（env 覆盖，默认 `~/.annoeva`）、`DB_PATH`、`LOCK_PATH`、`CONF_PATH`、`ARCHIVE_DIR`、`LOCKS_DIR`、`LAST_SCAN_PATH`；5 处改导入。**B5/B9/B11 的前置**（否则典型症状：cron 读 A 库、`pautoconf` 写 B 配置、webhook 读 C）。

**验收**：`ANNOEVA_HOME=/tmp/x` 下 addproject/cron/stat/notify 全链路读写同一域。

#### B18 · data 的 `err` 状态无人设置 / 每轮冗余写【低】

**核实**：schema 声明 `data [Y|N|err]`，代码只可能写 `'Y'`/`'N'`；且 `self.data == 'N'` 时每轮无条件 `update + commit`（值未变也写）。

**方案**：二选一——①补 `err` 语义（如 `Filter/GO.sign` 存在但为空 → err）；②从 schema 文档删掉落空的 `err`。写库前判 `if new != self.data`。

---

## 2. v3 R 项裁定与三处补强

| R 项 | 裁定 | 落地位置 |
|---|---|---|
| R1 锁放 NFS 自相矛盾 | **采纳**（改 `ANNOEVA_HOME/locks/`，补重复 workdir 校验） | B9 + B1 |
| R2 心跳粒度 + 告警去重 | **采纳**（逐项目刷新 + `{ts,proid,phase}` + `last_alert`；补 `notify_text`） | B3 |
| R3 `datetime('now')` 是 UTC | **采纳诊断，改优实现**（Python 侧 cutoff） | B11 方案 1 |
| R4 realpath 两级匹配 | **采纳并加一层**（L1 token → **L2 basename 预筛** → L3 realpath） | B6 |
| R5 killpg 前置身份校验 | **采纳，但缺组 leader 校验** | B8 §2.1 |
| R6 crontab 行 `shlex.join` | **采纳，但根因不在引号** | B12 §2.3 |

### §2.1 R5 补强：`killpg` 必须过"组 leader"校验（否则可能自杀 cron）

实测（本机）：

```
非 leader 子进程: child pid/pgid = 4166448 / 4166446   → leader? False
                  killpg(4166448) 实际会杀掉父进程的整个组
start_new_session=True: pid/pgid = 4166449 / 4166449   → leader? True
```

`start_new_session=True` 是**本次才加**的。集群上存量 wrapper 均为旧形式，其 pgid = **cron 进程的组**；此时 `rerun` 执行 `killpg(getpgid(old_wrapper_pid))` → SIGTERM 打到 cron 本身及同组进程。B6 的误杀会以更严重的形式复活。

**修正后顺序**：
1. 用 B6 的 `process_matches_worksh` 验明 pid 本人；
2. **`os.getpgid(pid) == pid` 才允许 killpg**（session leader 判据）；
3. 否则直接落 psutil 树遍历（旧 wrapper 的正确路径）；
4. `getpgid` 的 `ProcessLookupError` 需捕获（已彻底退出的 pid）；
5. 用第 1 步捕获的 `create_time` 二次校验，收敛 TOCTOU 窗口。

**且**：`start_new_session=True` **只能加在 `at_sh_v2` 的 Popen**。若顺手加到 `run()` 的 Popen，手动 `annoeva run` 会失去终端 Ctrl-C（用户唯一的现场中断手段）。

### §2.2 R3 改优：时间源统一到 Python

见 B11 方案 1。附带收益：可写"30d±1h 边界"确定性单测，否则 TZ 偏差只会在半年后审计对不上账时暴露。

### §2.3 R6 补强：`add_cron` 的检测与升级路径（根因不在引号）

现状：

```python
if line.find(f'{os.path.basename(self.program)} cron'.format()) > 0:
```

`get_annoeva_path()` 返回列表后 → `os.path.basename(list)` → `TypeError`。即使改 `program[0]`，检测串由 `'annoeva cron'` 变为 `'python3 -m annoeva.scripts.eva cron'`，于是：①存量 crontab 里的 `annoeva cron -m 1` 检测不到 → **追加第二条**，每 18 分钟起两个进程（flock 让其一空转，但排障成本翻倍）；②若此刻 `get_annoeva_path()` 返回占位串（B12），会把 `路径未找到 cron -m 1` 写进 crontab 并长期驻留（`conf` 只在人工执行时跑，不会自愈）。

**修正**：
1. 弃 basename 启发式，改稳定标记 + 原地替换：

   ```
   */18 * * * * <cmd> cron -m 1   # annoeva:cron:1
   0 0 1 * *    <cmd> cron -m 2   # annoeva:cron:2
   ```

   检测 `# annoeva:cron:` 前缀；命中则**替换该行**（顺带把老版本 `annoeva cron` 行重写为新解释器路径，等于免费完成升级迁移）。
2. 写入前校验命令可用（`shutil.which` 命中或 `-m` 入口冒烟），失败则拒绝改 crontab 并明确报错。
3. crontab 行**优先 `shutil.which('annoeva')`**（绝对、稳定、不随解释器路径变动），`-m` 形式 fallback；即 B12 拆成两个函数。

---

## 3. 批次、依赖与发布

| 批次 | 条目 | 前置 | 目标 |
|---|---|---|---|
| **第一批（止血）** | **B13 → B1 → B6 ∥ B3 ∥ B14** | — | 新用户可用、误杀止损、停摆可见、文档不误导 |
| **第二批** | B2、B10、B15、B7、B12、B16 | B13 已落（B2 文案） | 确定性与可诊断性；B16 为后续批次加保险 |
| **第三批** | **B17 → B5/B9/B8/B11**、B18、B4 清理 + B4a | B17 先行 | 集群语义与决策项 |
| **第四批（结构性，另立议题）** | autoconf worker 化 | 前三批 | B3 的最终解（见 §4） |

依赖要点：

- **B1 → B6**（token 比对依赖绝对 workdir）；B6 与 `run()` 改造无依赖，可与 B3 并行。
- **B17 → B9/B11/B5**（锁目录、归档目录、`ANNOEVA_HOME`）。
- **B13 → B2**（否则"请用 rerun"的提示无处生效）。
- 每批独立 commit + 全量回归；**第一批完成即可发 `1.3.1` 止血**，不必等全量。
- 版本号建议：`1.3.1`（一通）+ `1.4.0`（二、三批，含行为变更：`--force`、crontab 行格式、`doctor`）+ `2.0.0`（autoconf worker 化）。

## 4. 待决策 / 已自答

**已定（v3-final 结论）**

| # | 议题 | 结论 |
|---|---|---|
| 1 | B6 是否兼容存量 `sh -c` wrapper | **不需要**：DB 存的是 wrapper pid，token 天然命中；`sh -c` 子进程为 `['/bin/sh', work.sh]`。仅死代码 `at_sh` 产生的旧 pid 走宽限收尾（本次直接删 `at_sh`） |
| 2 | B3 默认超时 | 600s + 可配置；超时判 err 可接受（err 可重试，误报代价有界） |
| 3 | B9 选型与锁位置 | flock，锁在 `ANNOEVA_HOME/locks/`；`--force` 允许截断并文档标注 |
| 4 | B8 钩子失败语义 | 警告 + 继续本地 kill |
| 5 | B5 cronnode 范围 | 只拦 cron，不拦人工命令 |
| 6 | B11 保留策略 | 30 天 + CSV 归档，`done`/`err` 同等 |
| 7 | B1 存量迁移 | 只做 `doctor` 候选清单，不自动迁移 |

**待集群/产品确认**

| # | 议题 | 需要的输入 |
|---|---|---|
| 8 | B3 `autoconf_timeout_seconds` 取值 | 集群 autoconf 真实耗时 p95 |
| 9 | B5 是否强制 cronnode（跨节点操作习惯） | 运维确认是否存在跨节点 `stat`/`rerun` 需求 |
| 10 | B9 `--force` 是否允许截断在跑任务 `.o/.e` | 产品确认（建议允许 + 文档标注） |
| 11 | 第四批是否提前 | 若 B3 在第一批后仍频繁触发超时，则跳过 timeout 打磨直接做 worker 化，避免同一问题打两次补丁 |

## 5. 变更轨迹（便于逐版 diff）

| 条目 | v1 | v2 | v3 response | v3-final |
|---|---|---|---|---|
| B1 | 高 | 高（证据加强） | 接受 | 高 + **重复 workdir 校验** |
| B3 | 高 | 高（补 D 状态边界） | 接受 | 高 + **逐项目心跳/告警去重/`notify_text`** |
| B4 | 高·定时炸弹 | **推翻 → 低** | 认错 | 低（仅删 print） |
| B5 | 设计 | 设计（论据修正） | 接受 | 设计 + B17 前置 |
| B6 | 高（误判前置依赖） | 高（删依赖，补 2 漏洞） | 接受 | 高 + **三级匹配** |
| B8 | 设计 | 设计 + 进程组地基 | 接受 + R5 | 设计 + **组 leader 校验 + kill 顺序** |
| B9 | 中 | 中（改 flock） | 接受 + R1 | 中（本地锁 + `--force`） |
| B11 | 低 | 低 | 接受 + R3 | 低 + **Python 侧 cutoff** |
| B12 | 中 | 中（`-m` 优先） | 接受 + R6 | 中 + **拆两函数 + crontab 迁移** |
| B13–B18 | — | 新增 | 接受 | 保留（B13/B14 进第一批） |

## 6. 附录 A：取证清单（可复现）

```bash
# B6 误杀（tail 被认作项目进程并被 kill）
mkdir -p /tmp/p/Analysis; printf '#!/bin/bash\nsleep 60\n' > /tmp/p/Analysis/work.sh; : > /tmp/p/Analysis/work.sh.e
python3 - <<'EOF'
import os, subprocess, time, sys
sys.path.insert(0, '<repo>')
from annoeva.db.project import Project; from annoeva._utils import kill_worksh_tree
w = os.path.abspath('/tmp/p/Analysis/work.sh')
t = subprocess.Popen(['tail','-f', w+'.e'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(.4)
p = object.__new__(Project)
print(p._process_matches_worksh(t.pid, w))    # True  ← 期望 False
print(p._find_running_worksh_pid(w) == t.pid) # True
print(kill_worksh_tree(t.pid, w))             # True  ← tail 被杀
EOF

# B4 path() 未被移除 / files() 是 3.9+
for v in 3.8 3.12 3.13 3.14; do uv run --python $v --no-project python -c \
  "import importlib.resources as r; print('$v', r.path.__module__, hasattr(r,'files'))"; done

# B11 timezone：datetime('now') 是 UTC
python3 -c "
import sqlite3,datetime; c=sqlite3.connect(':memory:')
print(c.execute(\"select datetime('now')\").fetchone()[0], '|', datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))"

# §2.1 非 leader 进程的 pgid 是父进程的组
python3 -c "
import os,subprocess,time
c=subprocess.Popen(['sleep','5']); time.sleep(.2)
print('leader?', os.getpgid(c.pid)==c.pid); c.kill()"

# B13/B2/B10
HOME=/tmp/fresh python3 -c "from annoeva.db.update_db import addproject; addproject('P1','scrna','./relproj')"
#   -> Failed to add project: no such table: projects

# B6 修复方向：shell=True 的真实 cmdline
python3 -c "
import subprocess,psutil,time,os
os.makedirs('/tmp/p/Analysis',exist_ok=True); open('/tmp/p/Analysis/work.sh','w').write('sleep 5')
p=subprocess.Popen('/bin/sh /tmp/p/Analysis/work.sh',shell=True); time.sleep(.5)
print(psutil.Process(p.pid).cmdline())                          # ['/bin/sh','-c','/bin/sh /tmp/p/Analysis/work.sh']
print([c.cmdline() for c in psutil.Process(p.pid).children()])  # [['/bin/sh','/tmp/p/Analysis/work.sh']]
p.kill()"
```

## 7. 附录 B：版本兼容矩阵（实测）

| Python | `resources.path` | `resources.files` | 结论 |
|---|---|---|---|
| 3.8.20 | ✅（`_legacy`） | ❌ | 守住声明下限；**不得**改用 `files()` |
| 3.12.10 | ✅（`_legacy`） | ✅ | — |
| 3.13.13 | ✅（`_functional`，弃用已撤销） | ✅ | B4 的"移除"结论不成立 |
| 3.14.4 | ✅（`_functional`） | ✅ | 同上 |

## 8. 附录 C：v1.3.0 已修复项（基线，勿重复审查）

cron 双启动竞态（flock + 原子认领）、陈旧 sign 误判 done、pid 复用防误杀（**机制正确，匹配算法有缺陷 → B6**）、run() 收尾 pid 守卫、SQL 参数化、rerun -a 全量重扫、autoconf sign 判定、重试日志轮转（保留 10 份）、webhook 跃迁告警、decosh 包装双防线、文档 GO.sign 大小写。
