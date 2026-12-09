# annoeva 代码审查报告（v1.3.0 基线）

- 日期：2026-12-09
- 基线：v1.3.0（commit `765fee0`，含 cron 竞态修复、rerun 重扫、sign 判定、日志轮转、webhook 告警、decosh 双防线）
- 审查方式：按真实情景沿项目生命周期（入库 → 扫描 → 配置 → 执行 → 监控 → 人工干预 → 清理）逐阶段推演
- 状态：**全部为待评审发现，尚未实施任何修复**
- 测试基线：44 passed

严重度定义：
- 【高】会误杀无关进程、造成全系统停摆或静默数据错乱
- 【中】特定但现实可触发的功能失效 / 不健壮
- 【低】体验问题 / 功能缺口
- 【设计】需要集群侧约定或产品决策，不能由代码单方面修复

---

## 阶段一：addproject（项目入库）

### B1 · workdir 未规范化【高】

- 位置：`annoeva/db/update_db.py::addproject`、`annoeva/db/database.py::insert_tb_sql`、`annoeva/db/project.py::at_sh_v2`
- 情景推演：
  1. 用户在 `/data/proj` 下执行 `annoeva addproject -p X -d ./X001`（或 `-d ~/proj/X001`）。
  2. 相对路径 / `~` 原样入库。
  3. cron 的工作目录是 `$HOME`，与用户 shell 不同 → `check_dirstat/check_info/check_data` 的所有 `os.path` 探测指向错误位置，项目永远无法满足条件，或更糟——恰好命中 `$HOME` 下的同名目录，静默分析错误数据。
  4. 连锁放大：`at_sh_v2` 中 `os.chdir(f'{workdir}/Analysis')` 是**进程级副作用**。扫描循环串行处理所有项目，一个相对路径项目 chdir 后，后续项目若也是相对路径，解析基准已被污染。
- 修复方案：
  1. 入库时规范化：`workdir = os.path.abspath(os.path.expanduser(workdir))`（在 `addproject` 或 `insert_tb_sql` 单点处理）。
  2. `at_sh_v2` 删除 `os.chdir`，改 `subprocess.Popen(command, cwd=f'{workdir}/{analysis_dir}', ...)`，消除全局副作用。
  3. 存量数据迁移：一次性脚本对 DB 中已有相对路径 workdir 做 abspath 修正（以入库时的约定目录为基准，需人工确认基准）；或提供 `annoeva doctor` 检查命令列出可疑路径。
- 验证：新增测试——相对路径入库后 DB 中为绝对路径；两个项目连续扫描互不影响 cwd。

### B2 · projectid 可为 None / 重复时裸 traceback【中】

- 位置：`annoeva/scripts/eva.py::addproject_cli`（`-p` `default=None` 非必填）、`insert_tb_sql`
- 情景推演：用户漏敲 `-p` → INSERT 撞 `proid text unique not null` → sqlite3.IntegrityError 裸 traceback；重复添加同一项目同样裸崩，用户无法从 traceback 判断原因。
- 修复方案：`-p` 改 `required=True`；INSERT 前查重（或捕获 IntegrityError）输出友好信息："项目 X 已存在，如需重跑请用 rerun"。
- 验证：CLI 测试缺参报错、重复添加提示。

---

## 阶段二：cron 扫描（系统心脏）

### B3 · autoconf 在 cron 进程内同步执行且无超时【高，可致全系统停摆】

- 位置：`annoeva/db/project.py::autoconf_exe`（`tss.communicate()` 无 timeout）
- 情景推演：
  1. 某项目的 autoconf 程序挂死（NFS 卡顿、许可证服务器无响应、程序自身死循环）。
  2. `autoconf_exe` 在 **cron 扫描进程内**同步等待，永久阻塞。
  3. cron 持有 `cron.lock`（flock）不放 → 后续每 18 分钟的 cron 及手动 cron 全部 skip。
  4. **所有项目的状态更新、启动、收尾全部停摆**；且 webhook 只在状态跃迁时发送，停摆本身无任何告警——静默死亡。
  5. 对比：`run()` 无此问题——它是独立进程，work.sh 挂死只影响单项目（pstat 保持 run 是正确语义）。
- 修复方案：
  1. `tss.communicate(timeout=CONF_TIMEOUT)`，超时后 `kill_process_tree(tss.pid)`，判 `autoconf='err'`（现有跃迁告警自动覆盖此场景，形成闭环）。
  2. 超时值可配置（`annoeva.yaml` 如 `autoconf_timeout: 1800`，默认 30 分钟）。
  3. 可选加固：cron 扫描看门狗——整轮扫描超过阈值（如 15 分钟）打印告警；或 flock 持有时间写入锁文件供外部监控。
- 验证：测试用 sleep 脚本 + 极短 timeout，断言判 err、进程被清理、扫描继续处理后续项目。

### B4 · importlib.resources.path 在 Python 3.13+ 已移除【高，定时炸弹】

- 位置：`annoeva/config/conf.py::get_config_autoconf`、`add_config_autoconf`；`annoeva/scripts/eva.py::conf_cli`
- 情景推演：`importlib.resources.path` 3.11 弃用、**3.13 移除**。pyproject 声明 `python >=3.8.1,<4.0`。集群升级 Python 后：`get_config_autoconf` 抛 AttributeError → 被 `autoconf_exe` 外层捕获？——不会，AttributeError 发生在 `get_config_autoconf` 内部 try 之外（用户配置分支无 try；包内分支只捕 FileNotFoundError）→ 异常冒泡到扫描循环的 per-project except → 每轮每项目打印错误，autoconf 永远无法执行。
- 修复方案：迁移到 `importlib.resources.files("annoeva.config").joinpath("evaconf.yaml")` + `as_file`（需要真实文件路径给 yaml 读取和写入的场景注意：包内文件写入本身就不可靠，见 B4a）。
- 附带清理：`get_config_autoconf` 中遗留调试输出 `print(importlib.resources.path(...), 11111)` 污染 cron 日志，删除。
- B4a【设计】：`add_config_autoconf`（pautoconf 命令）直接写 site-packages 内的 evaconf.yaml——升级/重装包即丢失，且多用户环境无写权限。建议配置一律写用户级 `~/.annoeva/annoeva.yaml`（读取侧已支持用户级优先）。
- 验证：现有测试 + 在 3.13 环境跑通（CI 矩阵可加 3.13）。

### B5 · DB 与 flock 位于 NFS home 的可靠性【设计】

- 位置：`DB_PATH`/`LOCK_PATH` 固定 `~/.annoeva/`
- 情景推演：集群用户 home 常挂 NFS。SQLite WAL 依赖共享内存（-shm 文件）与 POSIX 锁语义，NFS 上不可靠（官方文档明确警告损坏风险）；flock 在 NFSv3 依赖 lockd，NFSv4 才映射为字节锁。多节点同时跑 cron（cronnode 检查只在 conf 命令时做，不阻止其他节点手动执行）时风险叠加。
- 修复方案（需决策）：
  1. 支持 `ANNOEVA_HOME` 环境变量（默认 `~/.annoeva`），文档建议指向节点本地盘；
  2. 或启动时检测文件系统类型（`os.statvfs`/`/proc/mounts`），NFS 上打印醒目警告；
  3. cronnode 校验从 conf 命令扩展到每次 cron 执行（读 yaml 比对 hostname，不符则退出），防多节点并发。
- 验证：环境变量单测；多节点行为需集群实测。

---

## 阶段三：运行与监控（最危险的发现）

### B6 · worksh 子串匹配导致误判与误杀【高】

- 位置：`annoeva/db/project.py::_process_matches_worksh`、`_find_running_worksh_pid`；`annoeva/_utils.py::kill_worksh_tree`
- 情景推演（三条真实路径）：
  1. 值班人员排查问题：`tail -f /path/Analysis/work.sh.e`。`'/path/Analysis/work.sh'` 是 `'/path/Analysis/work.sh.e'` 的**子串** → `_find_running_worksh_pid` 命中 tail 进程。
  2. `check_work_stat` 认为项目仍在运行，**把 tail 的 pid 写入 DB**，项目永远停在 'run'；真正的 wrapper 早已死亡也无人收尾。
  3. 另一人见项目卡 run 执行 `rerun` → `kill_worksh_tree` 同样子串命中 → **杀掉值班人员自己的 tail/终端进程树**。`vim work.sh`、`grep xxx work.sh`、`less work.sh.o` 全部同理。
- 修复方案：
  1. 匹配从"子串包含"改为 **cmdline 参数 token 级相等**：`any(arg == worksh or arg == worksh_abs for arg in proc.cmdline())`。
  2. 前置依赖：`run()` 目前 `Popen(f'/bin/sh {worksh}', shell=True)`——shell=True 时真实 cmdline 是 `['/bin/sh', '-c', '/bin/sh /path/work.sh']`，路径藏在 `-c` 整串里，token 匹配必然失配。改为 `Popen(['/bin/sh', worksh])`（列表、无 shell），cmdline 变为 `['/bin/sh', '/path/work.sh']`，token 精确命中；顺带修复路径含空格（见 B7）。
  3. `at_sh_v2` 的 wrapper 命令本就是列表形式（`[annoeva, 'run', '-p', proid, '-w', worksh]`），token 匹配天然兼容。
  4. `kill_worksh_tree` 与两个 `_match/_find` 函数统一改用同一 token 匹配工具函数（放 `_utils`，消除三处重复实现）。
  5. 兼容性注意：升级瞬间存量运行中的旧 wrapper 是 `sh -c` 形式，token 匹配不到 → check_work_stat 会走 5 秒宽限 + sign 判定收尾，行为可接受（一次性过渡）；如需平滑可在过渡版本同时接受"整串恰好等于 `/bin/sh {worksh}`"的 `-c` 参数精确匹配（不是子串）。
- 验证：测试——spawn 一个 cmdline 含 `work.sh.e` 的睡眠进程，断言不命中、DB pid 不被改写、kill_worksh_tree 拒杀；真实 wrapper 形式命中。

### B7 · 路径含空格全链路断裂【中】

- 位置：`annoeva/_utils.py::generate_shell`（content 拼接）、`annoeva/db/project.py::autoconf_exe`（`-in {workdir}/Analysis` 与 decosh 链）、`run()` 的 shell 字符串（B6 修复后消除）
- 情景推演：workdir 为 `/data/my project/X001` → autoconf.sh 内命令被空格切词，autoconf 程序收到错误参数；decosh 收到错误路径。
- 修复方案：生成 shell 内容时对所有路径参数 `shlex.quote()`；autoconf 程序路径若本身是复合命令（如 `sh /path/prog.sh`，见现有测试用法）需约定只 quote 路径部分——建议 get_config_autoconf 返回值约定为单一可执行文件路径，复合命令写法在文档中禁止或单独解析。
- 验证：含空格 tmp_path 的端到端测试。

### B8 · SGE 集群作业孤儿【设计】

- 位置：`_utils.py::kill_process_tree`（仅本地进程树）
- 情景推演：work.sh 通过 qsub 投递作业到计算节点。rerun/delete 杀掉本地 wrapper 树，但**计算节点上的作业继续运行**，继续向 Analysis 写结果；新一轮 pipeline 启动后两代作业并发写同一目录 → 结果损坏且难以察觉。
- 修复方案（需集群侧约定）：
  1. per-ptype 可配置 `kill_hook` 脚本（`annoeva.yaml`），kill 本地树之前先调用，由钩子内部执行 `qdel` 等集群操作（annoeva 核心不感知调度器细节）；
  2. 钩子入参约定：proid、workdir、pid；失败时打印警告但继续本地 kill（或中止，需决策）；
  3. 文档明确：无钩子时 rerun/delete 只保证本地进程终止。
- 验证：钩子调用顺序与入参单测；真实 qdel 需集群实测。

---

## 阶段四：收尾与人工操作

### B9 · 手动 `annoeva run` 无执行前认领【中】

- 位置：`annoeva/db/update_db.py::run`
- 情景推演：用户手动 `annoeva run -p X -w work.sh`，同时 cron 恰好认领启动 → 两条 pipeline 并发写同一 Analysis。现有 pid 守卫只防**状态覆盖**，防不了**双执行**。
- 修复方案：run() 执行前校验 DB：`pstat='run' AND pid=os.getpid()` 才继续；不满足则打印"该项目不由本进程持有，如确需强制执行请加 --force"并退出。`--force` 跳过校验（保留人工逃生门，文档标注风险）。at_sh_v2 先写 pid 后启动的时序需相应微调：改为**先 Popen 拿到 pid 并写库，wrapper 侧启动时轮询等待 pid 归属确认（短超时）**，或 at_sh_v2 通过命令行把"归属令牌"（如启动时间戳）传给 run，run 以令牌校验——两种实现需评审取舍（前者有时序窗口，后者改动面稍大，倾向令牌方案）。
- 验证：非归属 run 拒绝执行；--force 放行；cron 正常链路回归。

### B10 · stat -p 未知项目裸崩【低】

- 位置：`annoeva/db/update_db.py::stat`（`df.iloc[0]` 无空判断）
- 修复方案：空结果打印 "Project X not found"；顺带 worksh 为 NULL 时显示默认路径而非 "None.e"；docstring 笔误 `Args:∂` 修正。

### B11 · cron -m 2 清理未实现【低，功能缺口】

- 位置：`annoeva/db/update_db.py::cron` mode 2 为 TODO
- 情景推演：DB 无限增长；stat 默认过滤近 2 周尚可用，但 `-a` 全量输出逐年变慢。
- 修复方案（需决策保留策略）：删除 `pstat IN ('done','err') AND etime < now-30d` 的记录（只删 DB 记录不删文件）；删除前归档导出 CSV 到 `~/.annoeva/archive/`。清理同样纳入 cron_lock。

### B12 · get_annoeva_path 对安装布局脆弱【中】

- 位置：`annoeva/_utils.py::get_annoeva_path`
- 情景推演：`dist.locate_file("").parent.parent.parent / "bin"` 假设特定 site-packages 层级；pipx/conda/uv 布局下算出错误路径；异常时返回字符串 `"路径未找到"` 被当作命令拼进 autoconf 链与 Popen → 每 18 分钟报错一次，且报错信息（"路径未找到: command not found"）难以定位根因。
- 修复方案：
  1. 优先 `shutil.which('annoeva')`；
  2. fallback `[sys.executable, '-m', 'annoeva.scripts.eva']`（eva.py 已有 `__main__` 入口；需确认 `python -m annoeva.scripts.eva` 可用作等价入口）；
  3. 返回值改为列表（命令 argv），调用方拼接处相应调整；彻底失败时抛出明确异常而非返回中文占位字符串。
- 验证：which 命中/未命中两分支；-m 入口冒烟。

---

## 实施批次建议

| 批次 | 条目 | 理由 |
|---|---|---|
| 第一批（立即） | B6、B3、B1 | 误杀无辜进程 / 全系统静默停摆 / 静默数据错乱 |
| 第二批 | B4、B7、B9、B12、B2、B10 | 确定性与健壮性，改动面可控 |
| 第三批（需决策） | B8 kill_hook、B5 ANNOEVA_HOME + cronnode 强校验、B11 保留策略、B4a 配置写入位置 | 依赖集群约定或产品决策 |

## 给评审者的重点问题

1. B6 的 token 匹配过渡策略：是否需要兼容存量 `sh -c` wrapper（一次性过渡窗口 vs 精确 `-c` 整串匹配）？
2. B3 超时默认值 30 分钟是否符合真实 autoconf 耗时分布？
3. B9 归属校验采用"pid 先写库 + wrapper 轮询"还是"命令行令牌"？
4. B8 kill_hook 失败时应继续本地 kill 还是中止整个 rerun？
5. B5 是否强制 cronnode 校验（会阻止合法的跨节点手动 stat/rerun 吗？校验应只限 cron 还是全部写操作）？
6. B11 保留 30 天 + CSV 归档是否满足审计需求？

## 已修复项（v1.3.0 内，供评审者了解基线，无需重复审查）

cron 双启动竞态（flock + 原子认领）、陈旧 sign 误判 done、pid 复用防误杀（身份验证，但见 B6 子串缺陷）、run() 收尾 pid 守卫、SQL 参数化、rerun -a 全量重扫、autoconf sign 判定、重试日志轮转（保留 10 份）、webhook 跃迁告警、decosh 包装双防线、文档 GO.sign 大小写。
