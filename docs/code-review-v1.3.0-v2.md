# annoeva 代码审查报告 v2（v1.3.0 基线 · 核实修订版）

- 日期：2026-12-09
- 基线：v1.3.0（commit `765fee0`）
- 前版：`docs/code-review-v1.3.0.md`（v1）
- 本版性质：对 v1 全部条目做**源码取证 + 可复现实测**后的修订版。结论变化：**推翻 1 条（B4）、修正 2 条方案判断（B6 依赖关系、B9 实现选型）、修正 1 条论据（B5）、证据加强 3 条（B1/B2/B10/B12）、新增 6 条（B13–B18）、重排实施批次**。
- 条目编号与 v1 严格对齐（B1–B12 可逐条 diff），新增项从 B13 续号。
- 状态：**全部为待评审发现，尚未实施任何修复**
- 测试基线：44 passed（本地 Python 3.12.10）
- 核实环境：Python 3.8.20 / 3.12.10 / 3.13.13 / 3.14.4（uv 拉取的官方 CPython）

严重度定义（沿用 v1）：

- 【高】会误杀无关进程、造成全系统停摆或静默数据错乱
- 【中】特定但现实可触发的功能失效 / 不健壮
- 【低】体验问题 / 功能缺口
- 【设计】需要集群侧约定或产品决策，不能由代码单方面修复

---

## 0. 修订摘要（v1 → v2）

| 条目 | v1 结论 | v2 核实结论 | 变化 |
|---|---|---|---|
| B1 | 相对路径未规范化【高】 | **真实，且后果比 v1 更重**（静默 err、零日志） | 证据加强 + 方案补 2 点 |
| B2 | proid 裸崩【中】 | 真实（IntegrityError 已复现） | 不变 |
| B3 | autoconf 无超时【高】 | 真实 | 方案补边界（D 状态不可救）+ 默认值改 10 分钟 |
| B4 | `path()` 3.13 已移除【高·定时炸弹】 | **无此问题：3.13/3.14 实测可用，弃用已撤销** | **推翻**，降为【低·清理】 |
| B4a | 写 site-packages【设计】 | 真实 | 不变 |
| B5 | NFS 不可靠【设计】 | WAL 部分真实；**flock 论据不准确** | 论据修正 + 补前置项 B17 |
| B6 | 子串误杀【高】 | **真实（已复现误杀）**；但"前置依赖 run() 改造"**不成立** | 方案主体保留，删错误依赖，补身份校验加固 |
| B7 | 路径含空格【中】 | 真实 | 方案放宽（不禁止复合命令） |
| B8 | SGE 孤儿【设计】 | 真实 | 补"进程组"地基 |
| B9 | 无执行前认领【中】 | 真实，且附带日志截断 | 方案改 flock（放弃 pid 归属/令牌） |
| B10 | stat 裸崩【低】 | 真实（IndexError 已复现） | 扩大范围（3 处 finally） |
| B11 | cron -m 2 未实现【低】 | 真实（确认 TODO） | 补 SQL 细节 |
| B12 | get_annoeva_path 脆弱【中】 | 真实（占位串已复现） | 优先级倒置：`-m` 入口为首选 |
| B13 | — | **【高】首次 addproject 即失败（无表）** | 新增 |
| B14 | — | 【中】官方文档 `Info` vs 代码 `info` 死锁 | 新增 |
| B15 | — | 【中】wrapper 输出丢 DEVNULL，异常零诊断 | 新增 |
| B16 | — | 【中】无测试 CI（仅 release workflow） | 新增 |
| B17 | — | 【低】路径常量 5 处重复（ANNOEVA_HOME 前置） | 新增 |
| B18 | — | 【低】data 的 `err` 状态无人设置 / 每轮冗余写 | 新增 |

---

## 阶段一：addproject（项目入库）

### B1 · workdir 未规范化【高】

- 位置：`annoeva/db/database.py::insert_tb_sql`（无归一化）、`annoeva/scripts/eva.py::addproject_cli`（`-d` 无校验）、`annoeva/db/project.py:265` 与 `:307`（两处 `os.chdir`）

**核实：真实，且不是"用户手滑"，是文档教的。**

```
$ python3 -c "...insert_tb_sql('P1','scrna','./relproj')..."
stored: ('P1', './relproj')          # 原样入库，无 abspath/expanduser
```

`docs/快速开始.rst:26` 官方示例即相对路径：

```bash
annoeva addproject -p project001 -t rnaseq -d project
```

**后果比 v1 描述更重（推导，两条源码即可闭合）：**

1. cron 的 cwd = `$HOME`，`at_sh_v2` 在 `project.py:307` 执行 `os.chdir('./relproj/Analysis')` → 进程 cwd 变为 `$HOME/relproj/Analysis`；
2. wrapper 继承该 cwd 后，`run()`（`update_db.py:252` 之前）执行 `open('./relproj/Analysis/work.sh.o', 'w')` → 实际落到 `$HOME/relproj/Analysis/relproj/Analysis/work.sh.o` → 父目录不存在 → `FileNotFoundError`。

而 wrapper 的 stderr 是 `DEVNULL`（见 B15），**结果是 `pstat=err` + 空 `.e` + 零日志**，运维无法定位。同时 v1 指出的 `os.chdir` 进程级副作用真实存在：同一轮扫描中后续相对路径项目会以 `$HOME/relproj/Analysis` 为基准解析。

**修复方案（v2 修订）：**

1. 入库单点归一：`insert_tb_sql` 内 `workdir = os.path.abspath(os.path.expanduser(workdir))`。单点选 `insert_tb_sql` 而非 `addproject`，因为它是唯一 INSERT 入口，绕过 CLI 也无法写脏数据。
2. `addproject` 时校验目标目录存在（不存在则拒绝并提示），把打错的路径拦在入库前，而不是等 18 分钟后静默 err。
3. `os.chdir` → `subprocess.Popen(command, cwd=f'{workdir}/{analysis_dir}')`。这是**行为等价改造**（子进程 cwd 不变，`run()` 内相对路径语义不变），风险极低。注意 `at_sh`（`project.py:265`）有同样一行——它已是死代码（`grep` 全仓仅剩定义），同批删除或同步修正，避免后人复制。
4. 存量数据：v1 的"一次性迁移脚本"保留，但**必须由人工确认基准目录**——相对路径入库时丢失了"当时的 cwd"这一信息，代码无法自证。建议只输出候选清单 + 建议值，由人确认后执行；或提供 `annoeva doctor` 列出所有非绝对路径 workdir。

**验证：**相对路径入库后 DB 为绝对路径；不存在的目录被拒；两个项目连续扫描（其中一个触发 launch）后 cwd 未被污染。

---

### B2 · projectid 可为 None / 重复时裸 traceback【中】

- 位置：`annoeva/scripts/eva.py::addproject_cli`（`-p default=None`）、`insert_tb_sql`

**核实：真实，已复现。**

```
Failed to add project: NOT NULL constraint failed: projects.proid
proid None -> IntegrityError      # 随后 re-raise → click 打印 traceback
Failed to add project: UNIQUE constraint failed: projects.proid
duplicate -> IntegrityError
```

**修复方案：**`-p` 改 `required=True`；INSERT 前查重或捕获 `IntegrityError`，输出"项目 X 已存在，如需重跑请用 `annoeva rerun -p X`"。（注意：该提示的前提是先修 B13。）

---

## 阶段二：cron 扫描（系统心脏）

### B3 · autoconf 在 cron 进程内同步执行且无超时【高】

- 位置：`annoeva/db/project.py:195-196`

**核实：真实。**

```
project.py:195  tss = subprocess.Popen(f"sh {shell}", shell=True, stdout=stdo, stderr=stde)
project.py:196  tss.communicate()      # 无 timeout
```

调用链 `cron(1)` → `cron_lock()` → `update_projects_status()` → `autoconf_exe()`，即挂死时**持有 cron 锁**；后续每 18 分钟的 cron 全 skip，webhook 仅在状态跃迁时发送 → 停摆无告警。另需注意：`autoconf_exe` 在循环中排在 `at_sh_v2` 之前，挂死项目会阻塞**其自身及之后所有项目**的启动与收尾。

**边界（v1 未覆盖）：**timeout 只能救"子进程挂死"。若挂死点在 `open(conf_stdout,'w')` / `os.path.isfile()` 这类打在失联 NFS 上的系统调用（进程处于不可中断 D 状态），`timeout` 同样无效，cron 仍持锁死等。因此"防全系统停摆"不能只靠 timeout。

**修复方案（v2 修订）：**

1. `tss.communicate(timeout=CONF_TIMEOUT)` → 超时后 `kill_process_tree(tss.pid)` → **再 `tss.communicate()` 收尸**（v1 漏了这步，否则僵尸进程残留）→ 判 `autoconf='err'`，由现有跃迁告警闭环。
2. 默认值 **10 分钟**（v1 的 30 分钟偏大：autoconf 正常耗时是秒到分钟级；值应"大于正常耗时的数倍"而非"大于最坏情况"）。可配置项 `autoconf_timeout_seconds`，同时保留模块常量便于单测 monkeypatch。
3. 停摆告警改为**心跳**：扫描开始写 `~/.annoeva/last_scan`，`cron -m 1` 抢锁失败时按心跳年龄判断"已停摆 N 轮"并发 webhook。v1 提的"整轮扫描超阈值打印"不可实现——扫描卡住时它没有机会自我计时。

**验证：**`sleep` 脚本 + 极短 timeout，断言判 err、进程树被清理、无僵尸、扫描继续处理后续项目；心跳时间戳在正常与停摆两种路径下的行为。

---

### B4 · importlib.resources.path 在 Python 3.13+ 已移除【v1: 高·定时炸弹 → v2: 结论推翻】

- 位置：`annoeva/config/conf.py::get_config_autoconf`、`add_config_autoconf`；`annoeva/scripts/eva.py::conf_cli`

**核实：v1 的核心事实错误。**

```
$ uv run --python 3.12 --no-project python -c "..."
3.12  path.__module__ = importlib.resources._legacy        OK，无警告
$ uv run --python 3.13 --no-project python -c "..."
3.13  path.__module__ = importlib.resources._functional    OK，无警告
$ uv run --python 3.14 --no-project python -c "..."
3.14  path.__module__ = importlib.resources._functional    OK，无警告
```

3.13 移除的是**废弃的 `_legacy` 模块**；`path()` 本身被重新实现为 `as_file(_get_resource(...))` 的薄封装并**保留**，弃用标记同时撤销。因此 v1 的推演链（"升级后 AttributeError → 每轮每项目报错 → autoconf 永远无法执行"）不成立。

同时 v1 提出的替代方案有一个**新的兼容性陷阱**：

```
$ uv run --python 3.8 --no-project python -c "import importlib.resources as r; ..."
3.8 has files: False   has path: True
```

`importlib.resources.files` 是 **3.9+**，而 `pyproject.toml` 声明 `python = ">=3.8.1,<4.0"`。照 v1 直接改成 `files()` 会把"未来炸弹"换成"当下故障"。落地必须二选一：抬到 `>=3.9`，或加 `importlib_resources` 回退依赖。

**v2 结论与方案：**降为【低·清理】，与版本升级解耦：

1. 删除 `conf.py:112` 的调试残留 `print(importlib.resources.path(...), 11111)`（这条真实污染 cron 日志，是 v1 里唯一确定成立的部分）。
2. 读取侧如要现代化，用 `files("annoeva.config").joinpath("evaconf.yaml").read_text()` 直读，**不要用 `as_file` 去读**（在 zip/非文件系统 loader 下它会产出临时副本，语义不同）；同时按上面二选一处理 3.8。
3. `eva.py::conf_cli` 里的打印路径同理，顺手改成 `files()`/`__file__` 均可。

### B4a · pautoconf 写 site-packages【设计】

**核实：真实。**`add_config_autoconf` 用 `importlib.resources.path` 拿到包内 `evaconf.yaml` 后原地 `open(..., 'w')`：普通用户无写权限（`PermissionError` 已被捕获但只打印），root 安装则升级/重装即丢失，多用户环境互相覆盖。

**方案：**配置一律写用户级 `~/.annoeva/annoeva.yaml`（`get_config_autoconf` 已优先读用户级，读写对称后逻辑自洽）；包内 `evaconf.yaml` 降级为只读默认值。`pautoconf` 命令改为写用户配置文件并打印实际路径。

---

### B5 · DB 与 flock 位于 NFS home 的可靠性【设计】

- 位置：`update_db.py::DB_PATH/LOCK_PATH`（`~/.annoeva/`）、`conf.py::cronlist.__post_init__`（cronnode 校验）

**核实：结论成立，但 v1 的一条论据不准确。**

- **成立**：`PRAGMA journal_mode=WAL`（`database.py:37`）依赖 `-shm` 共享内存映射，SQLite 官方明确说明 WAL 不适用于网络文件系统；多节点同时写会带来损坏/`database is locked` 风险。
- **不准确**：v1 说"flock 在 NFSv3 依赖 lockd，NFSv4 才映射为字节锁"。实际 Linux 自 2.6.12 起就在 NFS 上用 fcntl 字节锁**模拟** `flock()`，v3/v4 都可用；真实风险是**锁服务无响应时调用挂死**（回到 B3 的 D 状态问题），而非语义不支持。评审时若按 v1 的论据辩护会被一句反驳带偏，建议改用"WAL 需共享内存 + NFS 挂起会阻塞持锁进程"。
- **成立**：`cronnode` 校验只发生在 `annoeva conf`（`cronlist.__post_init__`，`eva.py:170`）；`main()` 里的自动注册已被注释（`eva.py:52-54`），因此第二台节点手动跑 `cron -m 1` 完全不受拦截。

**方案（需决策）：**①支持 `ANNOEVA_HOME`（默认 `~/.annoeva`），文档建议指向节点本地盘；②启动时探测 NFS 并打印醒目警告；③`cronnode` 校验从 `conf` 扩展到每次 `cron` 执行（只拦 cron，不拦人为 `stat`/`rerun`——见"重点问题 5"）。**前置项：B17。**

---

## 阶段三：运行与监控

### B6 · worksh 子串匹配导致误判与误杀【高】

- 位置：`annoeva/db/project.py:345`（`_process_matches_worksh`）、`:355`（`_find_running_worksh_pid`）、`annoeva/_utils.py:211`（`kill_worksh_tree._matches_cmd`）

**核实：真实，已端到端复现误杀。**

```
worksh = /tmp/probe4/Analysis/work.sh ; 起一个 tail -f work.sh.e（真实存在的 .e 文件）
tail cmdline: ['tail', '-f', '/tmp/probe4/Analysis/work.sh.e']
_process_matches_worksh(tail_pid)      -> True          # 身份校验被绕过
_find_running_worksh_pid(worksh)       -> 4164655       # = tail 的 pid，会被写回 DB
kill_worksh_tree(tail_pid, worksh)     -> True          # tail 被 SIGTERM 杀死
```

三条真实危害（按后果排序）：

1. **静默卡死**：wrapper 已死但值班人员在 `tail -f work.sh.e` → 项目被永久判定"仍在运行"，`check_work_stat` 不进入收尾分支 → **既不判 err 也不发 webhook**；卡住时长 = tail 的存活时长。
2. **误杀**：此状态下 `rerun`/`delete` 的 `kill_worksh_tree` 会杀掉 tail；更糟的是 `vim .../work.sh` 同样命中 → SIGTERM 到编辑器，**可能丢失对 work.sh 的未保存修改**（这是脚本生成物，但改动是本轮调试成果）。
3. **pid 复用防线失效**：`_process_matches_worksh` 本是 v1.3.0 加的 pid 复用防护，但子串匹配让它形同虚设——pid 复用后的任意进程只要命令行里出现该路径就被认作本人。

**修复方案（v2 修订）：**

1. 匹配改为 **cmdline token 级相等**，并抽成 `_utils` 单一实现供三处调用。
2. **删除 v1 的"前置依赖"**：实测 `Popen(f'/bin/sh {worksh}', shell=True)` 的进程链为

   ```
   ['/bin/sh', '-c', '/bin/sh /tmp/evatest/work.sh']
   ['/bin/sh', '/tmp/evatest/work.sh']          ← 子进程，token 可命中
   ['sleep', '30']
   ```

   而 `at_sh_v2` 记录的 DB pid 是 **wrapper**（`annoeva run -p X -w <worksh>`，`worksh` 本就是独立 argv token）。所以 token 匹配**今天就能命中**，B6 不需要等 `run()` 改造，可独立上线。`run()` 改列表形式只剩两个理由：修空格（B7）与整洁——不是 B6 的前置。
3. **真正的顺序依赖是 B1 → B6**：token 比对用 `os.path.abspath(worksh)`，workdir 为相对路径时 abspath 按 cron cwd 解析，永远失配。
4. 匹配函数需补两个漏洞（v1 未提）：
   - 相对路径 invocation（`cd Analysis && sh work.sh` → argv `['sh','work.sh']`）与软链接路径会漏匹配 → 用 `os.path.realpath` + `proc.cwd()` 归一后再比；
   - `AccessDenied` 分支 `return psutil.pid_exists(pid)` 是身份校验后门（pid 复用时误判为"仍在运行"）→ 改为保守返回 False。
5. 身份校验加固（可选但低成本）：记录/比对 `proc.create_time()` 与 `stime`，比命令行更强的防复用证明。
6. 过渡兼容：v1 的重点问题 1 **基本不成立**——存量 wrapper 也能被 token 命中，只有死代码 `at_sh` 产生的旧 pid 需走 5 秒宽限 + sign 判定收尾（一次性、可接受）。

**验证：**spawn `tail -f work.sh.e` / `vim work.sh`（用 `python -c` 模拟 argv 含该路径即可），断言不命中、DB pid 不被改写、`kill_worksh_tree` 拒杀；真实 wrapper 形式命中；相对路径 invocation 命中。

---

### B7 · 路径含空格全链路断裂【中】

- 位置：`annoeva/_utils.py::generate_shell`（content 与 `.sign` 路径拼接）、`annoeva/db/project.py::autoconf_exe`（`-in {workdir}/{analysis_dir}`）、`update_db.py:252` 的 `sh {worksh}`

**核实：真实**（三处均未引号化；`at_sh_v2` 的列表形式本身安全）。

**方案（v2 修订）：**不要沿用 v1 的"约定单一可执行文件 / 文档禁止复合命令"——那会破坏现有测试里的 `sh /path/prog.sh` 用法。改为：

- 配置值用 `shlex.split()` 解析为 argv；
- 命令行用 `shlex.join([*prog_argv, '-in', analysis_path, '-t', ptype])` 重建。

单一可执行文件与复合命令两种写法都自动正确加引号，无需文档禁令。`generate_shell`/`decorate_shell` 里 `> {shell}.sign` 同样 `shlex.quote`。

---

### B8 · SGE 集群作业孤儿【设计】

**核实：真实**（`kill_process_tree` 只遍历本地 psutil 树）。

**方案（v2 修订，加一层地基）：**
1. 先给 `at_sh_v2` 的 `Popen` 加 `start_new_session=True`，kill 时优先 `os.killpg(os.getpgid(pid), sig)`。理由：psutil 的 `children(recursive=True)` 抓不到已 double-fork 重新挂父的进程，而 pipeline 里 `nohup ... &` 很常见——这层不补，`kill_hook` 也只能杀到"杀得动的那部分"。
2. 再做 per-ptype `kill_hook`（先钩子后本地 kill，钩子入参 proid/workdir/pid），核心不感知调度器。
3. 钩子失败语义见"重点问题 4"。

---

## 阶段四：收尾与人工操作

### B9 · 手动 `annoeva run` 无执行前认领【中】

- 位置：`annoeva/db/update_db.py::run`

**核实：真实，且顺手发现一处更直接的破坏。**`run()` 无任何前置校验就执行，而它开篇即

```python
with open(f'{worksh}.o', "w") as stdo, open(f'{worksh}.e', "w") as stde:
```

以 `"w"` **截断正在运行任务的 `.o`/`.e`** —— 双执行不只是"两条 pipeline 并发写 Analysis"，还会让在跑任务的日志当场清零（v1 未提）。

**方案（v2 换选型）：**放弃"pid 归属校验"与"命令行令牌"，改为 `run()` 启动前对 `{workdir}/Analysis/.work.lock` 取**非阻塞 flock**：

- 抢不到 → 打印"该项目正在执行（pid/发起者见 DB），如确需强制执行请加 `--force`"并退出；`--force` 跳过。
- 相对 v1 两个方案的优势：无"先 Popen 还是先写库"的时序窗口；无需 schema 变更（v1 的令牌方案若新增列，`create table if not exists` **不会给存量 DB 加列**，必须补 `ALTER TABLE` 迁移——v1 漏了这点；若坚持令牌，建议复用 `p_args` 存令牌以免迁移）；顺带覆盖 v1 未覆盖的"手动 vs 手动"双执行；锁随进程退出自动释放，无陈旧状态。
- DB 的 `pstat/pid` 继续只承担"报告状态"职责，不承担互斥职责——职责单一，与现有 `claim_tb_value_sql` 的语义也不冲突。

**验证：**并发起两个 `annoeva run`，第二个被拒；`--force` 放行且不破坏 `.o/.e`（`--force` 语义下允许截断，需文档标注）；cron 正常链路回归。

---

### B10 · stat -p 未知项目裸崩【低】

- 位置：`update_db.py::stat`

**核实：真实，已复现。**

```
stat unknown -> IndexError: single positional indexer is out-of-bounds
```

**v2 扩大范围（同类缺陷 3 处）：**`addproject` / `dele` / `stat` 的 `finally: tbj.close_db()` 在 `SQLiteDB(...)` 构造抛错时 `tbj` 未绑定 → `NameError` **掩盖原始异常**（例如 B13 的"no such table"在 stat 路径上会被替换成 NameError）。

**方案：**空结果打印 `Project X not found`；`worksh` 为 NULL 时显示默认路径而非 `None.e`；`tbj = None` 初始化 + `finally: if tbj: tbj.close_db()`；修正 docstring 笔误 `Args:∂`。

---

### B11 · cron -m 2 清理未实现【低，功能缺口】

**核实：真实**（`update_db.py::cron` mode 2 仅 `pass`，而 `add_cron` 已按月注册 `cron -m 2`）。

**方案（补落库细节）：**`etime` 是文本列且格式为 `%Y-%m-%d %H:%M:%S`，可直接字典序比较：

```sql
DELETE FROM projects WHERE pstat IN ('done','err')
  AND etime <> '' AND etime IS NOT NULL
  AND etime < datetime('now','-30 days');
```

删除前导出 CSV 到 `~/.annoeva/archive/`；整个清理同样纳入 `cron_lock`。保留策略见"重点问题 6"。

---

### B12 · get_annoeva_path 对安装布局脆弱【中】

- 位置：`annoeva/_utils.py::get_annoeva_path`

**核实：真实，占位串已复现。**

```
get_annoeva_path() -> '路径未找到'   exists: False      # 源码 checkout / 未安装态
```

该返回值被三处当命令使用：`autoconf_exe` 拼进 autoconf.sh 链（`路径未找到: command not found`）、`at_sh_v2` 作 argv[0]（Popen `FileNotFoundError`）、`conf_cli` 写入 crontab 行。`dist.locate_file("").parent.parent.parent/'bin'` 在 venv/conda/pipx/`--user` 布局下**恰好**都成立（都遵循 `<prefix>/lib/pythonX.Y/site-packages`），纯属巧合，无任何保证。

**方案（v2 优先级倒置）：**

1. **首选** `[sys.executable, '-m', 'annoeva.scripts.eva']`——实测可用（`python -m annoeva.scripts.eva version` / `--help` 正常，`eva.py` 已有 `__main__`）。优势：绑定"当前运行解释器"，不会像 `shutil.which('annoeva')` 那样在 conda base / venv 混装时挑错环境。
2. 次选 `shutil.which('annoeva')`。
3. 返回 **argv 列表**；彻底失败抛明确异常，不返回中文占位串。同步 3 个调用点：`autoconf_exe`（`shlex.join` 拼 shell）、`at_sh_v2`（列表拼接）、`conf_cli`（写 crontab 需 `shlex.join`）。

---

## 新增发现（v2）

### B13 · 首次使用 addproject 直接失败（无表）【高】

- 位置：`annoeva/db/database.py::SQLiteDB.__post_init__`、`annoeva/scripts/eva.py:52`（`#personal_config()` 被注释）

**核实：真实，已复现。**

```
$ HOME=/tmp/fresh annoeva addproject -p P1 -t scrna -d ./relproj
Failed to add project: no such table: projects
```

`__post_init__` 只 `makedirs` 不建表；建表只发生在 `personal_config()`，而它仅由 `annoeva conf` 调用（`eva.py:170`），`main()` 里的自动调用已被注释。即 README 的 `pip install → addproject` 顺序**必然失败**，用户必须先"conf 一下"。

为什么定【高】而不是【低】：这是新用户的第一条命令，失败信息（`no such table`）不含任何"请先运行 annoeva conf"的指引；且 B2 的友好提示（"已存在请用 rerun"）在无表时也无从触发。

**方案：**`SQLiteDB.__post_init__` 内调用幂等的 `self.crt_tb_sql()`（`create table if not exists` 天然幂等），彻底消除"库存在但表不存在"的中间态；`personal_config` 的建表职责随之变成冗余保险。

---

### B14 · 官方文档 `Info` 大写 vs 代码 `info` 小写【中】

- 位置：`docs/快速开始.rst:20`（同时 `:29` 的“将 info.xlsx 放入 Info 目录”同错）、`annoeva/db/project.py:94`

```
快速开始:20  mkdir -p project/{Analysis,Info,Filter}
project.py:94  os.path.isdir(f'{self.workdir}/info')      # 小写
```

**核实：真实。**Linux 大小写敏感 → 照文档建目录的用户 `dirstat` 永远 `N`，项目永久停在 `-`，无任何提示、无告警。同一文档还写了不存在的命令 `annoeva start`（`eva.py` 无 start 子命令）。

**方案：**文档统一为 `info`（并核对 `状态监控.rst`/`配置指南.rst` 是否同错）；`check_dirstat` 打印实际探测的缺失子目录，把"卡在 `-`"变成可诊断信息。零风险，建议进第一批。

---

### B15 · wrapper 输出丢 DEVNULL，异常零诊断【中】

- 位置：`annoeva/db/project.py:308`（`Popen(command, stdout=DEVNULL, stderr=DEVNULL)`）

**核实：真实。**wrapper（`annoeva run`）自身的异常——路径拼接失败（B1）、DB 锁、`get_annoeva_path` 占位串（B12）、`--force` 之外的校验失败——全部丢弃，只留 `pstat=err`、空的 `.e` 和 `work.sh.e: No such file`。这是 B1/B12 难以定位的放大器：先修 B1/B12 而不修这条，下一个未预见的异常依然是静默的。

**方案：**重定向到 `{analysis_dir}/wrapper.log`（追加 + 大小上限或复用 `AUTOCONF_LOG_HISTORY` 的轮转思路）；或至少写入 `{worksh}.e` 的头部（注意不要与 pipeline 自身的 stderr 互相覆盖）。

---

### B16 · 无测试 CI【中】

**核实：真实。**`.github/workflows/` 仅 `release`（构建 + PyPI 发布），**没有任何 pytest 工作流**。因此"44 passed"只是本机事实，`pyproject` 声明的 `>=3.8.1,<4.0` 无任何版本被实际验证——这正是 B4 类"某版本才炸"的误判温床（v1 断言 3.13 移除，一行实测就能推翻）。

**方案：**新增 `test.yml`（push/PR，pytest）；矩阵至少 `3.8` + `3.12` + `3.13`（3.8 用于守住声明下限；3.13 用于验证 `files()` 迁移若采用则必须抬下限）。B4/B7 这类"跨版本/路径含空格"的验证才有落点。

---

### B17 · 路径常量 5 处重复（ANNOEVA_HOME 前置）【低】

**核实：真实。**`update_db.DB_PATH`/`LOCK_PATH`、`conf.DB_PATH`/`DB_DIR`、`eva.DB_DIR`、`notify.CONF_PATH` —— 4 个文件 5 个常量，各自 `Path.home()/'.annoeva'`。B5 的 `ANNOEVA_HOME` 若不先收敛，必然改一处漏三处（典型症状：cron 读 A 库、`pautoconf` 写 B 配置、webhook 读 C）。

**方案：**新增 `annoeva/paths.py`（`ANNOEVA_HOME = os.environ.get(...) or ~/.annoeva`，派生 `DB_PATH`/`LOCK_PATH`/`CONF_PATH`/`ARCHIVE_DIR`），4 处改为导入。作为 B5/B11 的前置，工作量半小时。

---

### B18 · data 状态的 `err` 无人设置 / 每轮冗余写【低】

- 位置：`annoeva/db/project.py::check_data`

**核实：真实。**schema 文档声明 `data [Y|N|err]`，但代码只可能写入 `'Y'`/`'N'`（`self.data` 初值），`err` 分支从未产生；且该函数在 `self.data == 'N'` 时每轮扫描都无条件 `update_tb_value_sql` + `commit`（值未变也写）。

**方案：**要么补上 `err` 语义（如 `Filter/GO.sign` 存在但为空 → err），要么从 schema 文档里去掉落空的 `err`；写库前判 `if new != self.data`。低成本清理项。

---

## 实施批次（v2 重排）

| 批次 | 条目 | 理由 |
|---|---|---|
| **第一批（立即）** | **B13**、**B1**、**B6**、**B3**、**B14** | B13 是新用户第一条命令就失败（比 B2 更早拦人）；B1↔B6 有顺序依赖（**B6 先等 B1**）但**不依赖 `run()` 改造**，可与 B3 并行；B14 是零风险文档修正，顺手带上 |
| **第二批** | B2、B10、B15、B7、B12、B16 | 确定性与健壮性；B15 应在 B1/B12 之后立即跟上，否则新异常依旧静默 |
| **第三批（需决策）** | B17→B5、B9、B8、B11、B18、B4+B4a | 依赖集群约定或产品决策；B17 是 B5 的前置（半小时工作量）；B4 已降为低优先度的清理项 |

与 v1 的差异：①B13 提到最前；②B4 从第一批降到最后一批；③新增"B1 → B6"顺序约束（v1 误判为"run() → B6"）；④B14/B16 补入。

## 给评审者的重点问题（v2 更新）

1. ~~B6 是否需要兼容存量 `sh -c` wrapper~~ → **已自答，不成立**：DB 记录的是 wrapper pid，token 天然命中；`sh -c` 的子进程实际是 `['/bin/sh', work.sh]`。仅死代码 `at_sh` 产生的旧 pid 需一次宽限收尾。**新问题**：token 匹配是否需要 `realpath` 归一（覆盖相对路径调用与软链接）——建议要，成本一次 `proc.cwd()` 调用。
2. **B3 超时默认值**：v2 建议 10 分钟。需集群侧给出 autoconf 真实耗时分布（p95）来确定；另外确认是否接受"超时即判 err 并发告警"的语义（对慢但合法的 autoconf 是误报）。
3. **B9 选型**：v2 建议 flock（无窗口、无迁移、覆盖手动 vs 手动），而非 v1 的 pid 归属/命令行令牌。需确认：`--force` 是否允许截断在跑任务的 `.o/.e`（建议允许并在文档标注风险）；Analysis 目录锁文件是否可接受（会出现在项目目录里）。
4. **B8 kill_hook 失败语义**：继续本地 kill vs 中止整个 rerun。v2 建议"警告 + 继续本地 kill"（本地 wrapper 不清掉会让项目卡 run，代价大于调度器残留）。
5. **B5 cronnode 校验范围**：v2 建议只拦 `cron`，不拦人为 `stat`/`rerun`/`delete`（后者是故障时的人工逃生门，拦掉等于让人在错节点上无计可施）。需确认集群是否有跨节点操作习惯。
6. **B11 保留策略**：30 天 + CSV 归档是否满足审计需求；`err` 项目是否也给 30 天（建议是，但要先确认 webhook 之外没有别的地方依赖历史 err）。
7. **新增**：B1 存量数据迁移的**基准目录**无法由代码自证（相对路径入库时丢失了当时的 cwd）。建议只输出候选清单 + 建议值，由人工确认；或先只做 `doctor` 检查不做自动迁移——需产品决策。
8. **新增（结构性）**：B3 的 timeout 救不了 NFS 挂死。是否值得把 autoconf 执行也从 cron 进程移出（照 `at_sh_v2` 的 wrapper 模式，cron 只 claim + launch）？这样 cron 单轮扫描时长有上界，B3 的超时只作为 worker 侧保险。代价是多一个进程与一次状态跃迁，需权衡。

## 已修复项（v1.3.0 内，基线说明，无需重复审查）

cron 双启动竞态（flock + 原子认领）、陈旧 sign 误判 done、pid 复用防误杀（**身份验证机制正确，但匹配算法有缺陷 → B6**）、run() 收尾 pid 守卫、SQL 参数化、rerun -a 全量重扫、autoconf sign 判定、重试日志轮转（保留 10 份）、webhook 跃迁告警、decosh 包装双防线、文档 GO.sign 大小写。

## 附录：核实方法与可复现命令

```bash
# B6 子串误杀（真机复现：tail 被认作项目进程并被 kill）
mkdir -p /tmp/p/Analysis && printf '#!/bin/bash\nsleep 60\n' > /tmp/p/Analysis/work.sh
: > /tmp/p/Analysis/work.sh.e
python3 - <<'EOF'
import os, subprocess, time, sys
sys.path.insert(0, '<repo>')
from annoeva.db.project import Project
from annoeva._utils import kill_worksh_tree
w = os.path.abspath('/tmp/p/Analysis/work.sh')
t = subprocess.Popen(['tail','-f', w+'.e'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(0.4)
p = object.__new__(Project)
print(p._process_matches_worksh(t.pid, w))   # True  ← 期望 False
print(p._find_running_worksh_pid(w) == t.pid) # True
print(kill_worksh_tree(t.pid, w))            # True  ← tail 被杀
EOF

# B4 importlib.resources.path 未被移除（3.12/3.13/3.14 均可用）
for v in 3.8 3.12 3.13 3.14; do
  uv run --python $v --no-project python -c \
    "import importlib.resources as r; print('$v', r.path.__module__, hasattr(r,'files'))"
done

# B13/B2/B10 首次使用与边界
HOME=/tmp/fresh python3 -c "from annoeva.db.update_db import addproject; addproject('P1','scrna','./relproj')"
#   -> Failed to add project: no such table: projects

# B6 修复方向验证：shell=True 的真实 cmdline
python3 -c "
import subprocess,psutil,time
p=subprocess.Popen('/bin/sh /tmp/p/Analysis/work.sh',shell=True); time.sleep(.5)
print(psutil.Process(p.pid).cmdline())            # ['/bin/sh','-c','/bin/sh /tmp/p/Analysis/work.sh']
print([c.cmdline() for c in psutil.Process(p.pid).children()])  # [['/bin/sh','/tmp/p/Analysis/work.sh']]
p.kill()"
```
