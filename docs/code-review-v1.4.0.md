# annoeva 代码审查 v1.4.0 基线（场景推演版）

- 日期：2026-12-09
- 基线：`d108726`（Batch 4: autoconf worker-ization），版本 1.4.0
- 前序文档：`code-review-v1.3.0.md` → `-v2.md` → `-v2-response.md` → `-v3-final.md` → `-v3-final-notes.md`（B1–B18 已全部实施）
- 本文编号 **C1–C26**，与 v1.3.0 的 B1–B18 不复用，避免与历史条目混淆
- 审查方法：**不做静态清单式挑错，而是沿"一个真实项目从入库到上线"的时间轴正向推演**——建库 → 上传 info/数据 → autoconf → 提交作业 → 值班排障 → 换节点/重建环境 → 月度清理 → 半年后的规模效应，看每一步在什么条件下会失效、失效后谁来兜底
- 结论定位：状态机本身是收敛的（sign + 进程探测 + 5s 宽限 + 归属守卫 + per-proid flock），单点故障基本能在 1–2 个扫描周期内自愈。真正的风险集中在三处：
  1. **全过程依赖"18 分钟一次的外部 cron"，而它静默死亡时无人知晓**
  2. **几处"非原子 / 无上限 / 无身份校验"的操作，会在人工介入的真实时刻放大成事故**
  3. **运维可见性不足，卡住时看不出卡在哪**

严重度定义沿用 v3-final：`高` = 误杀/停摆/静默错数据；`中` = 现实可触发的失效；`低` = 体验与缺口；`设计` = 需集群约定或产品决策。

---

## 0. 裁决总表

| 条目 | 严重度 | 真实 | 位置 | 一句话 | 建议批次 |
|---|---|---|---|---|---|
| C1 生成/执行 work.sh 无互斥且写非原子 | 高 | ✅ | `_utils.py:23/54/41/82`、`project.py:219/248` | 重写脚本可能与正在执行的 `sh` 重叠，执行串位 | 五 |
| C2 `cron -m 2` 与 `-m 1` 固定撞车 | 高 | ✅ | `conf.py:82-83` | 每月清理被整月跳过 | 五 |
| C3 autoconf 重试无上限 + 告警策略倒置 | 高 | ✅ | `project.py:155/160/262/324` | 失败静默无限重试；崩溃则每 18min 刷告警 | 五 |
| C4 `_read_log_tail` 全量读 `.e` | 高 | ✅ | `notify.py:55` | 一条 GB 级 stderr 可 OOM 掉整轮扫描 | 五 |
| C5 `kill_hook` 拿到未校验 pid | 高 | ✅ | `database.py:237`、`update_db.py:321` | 全库最强调"防误杀"，唯独钩子绕过校验 | 六 |
| C6 身份判定 token 相等 ≠ 执行者身份 | 高 | ✅ | `_utils.py:241` | `vim/less/tail -f work.sh` 被误判/误杀 | 六 |
| C7 crontab 写入非原子且不看返回码 | 高 | ✅ | `conf.py:115` | 中断即留下半截 crontab | 五 |
| C8 配置文本追加导致重复 YAML key | 高 | ✅ | `conf.py:54/59` | 静默清空 webhook 与 autoconf | 五 |
| C9 `query_record` SQL 语义错误 | 中 | ✅ | `database.py:207` | `WHERE ? = ?` 命中时返回全表 | 五 |
| C10 cronnode 不匹配静默死亡 | 高 | ✅ | `update_db.py:161`、`eva.py:168` | 全站停摆且无告警 | 五 |
| C11 无死人心跳（dead-man's switch） | 高 | ✅ | `update_db.py:31/42` | cron 整体消失时系统无任何信号 | 五 |
| C12 每项目最多 3 次全进程表扫描 | 中 | ✅ | `project.py:428/458/478`、`project.py:277` | O(项目 × 进程) 放大 | 七 |
| C13 每陈旧项目 `sleep(5)` 且持全局锁 | 中 | ✅ | `project.py:317/474` | 扫描时长不可控 | 七 |
| C14 claim 与 pid 写入非原子 | 中 | ✅ | `project.py:369/401` | 秒级失败的任务收尾落空，状态晚一拍 | 七 |
| C15 `kill_worksh_tree` 布尔值语义混淆 | 中 | ✅ | `_utils.py:323` | 重启后 `delete/rerun` 永久报"无法终止" | 六 |
| C16 `/bin/sh` 执行 `#!/bin/bash` 脚本 | 中 | ✅ | `update_db.py:457`、`project.py:231` | 用户 work.sh 含 bash 语法即崩 | 五 |
| C17 写侧未指定 encoding | 中 | ✅ | `_utils.py:23/54` | 非 UTF-8 locale 下中文路径写崩/乱码 | 五 |
| C18 info/data 仅判"存在" | 中 | ✅ | `project.py:114/128` | 传输中的 0 字节文件被接受，必错且需人工 | 五 |
| C19 workdir 去重先查后插 + 只比 workdir | 中 | ✅ | `database.py:120-131` | 并发插入可双跑；共享 Analysis 未拦 | 七 |
| C20 删除/重跑不杀 autoconf worker | 中 | ✅ | `database.py:224-243`、`update_db.py:310-331` | 已删项目仍在烧 CPU 写目录 | 六 |
| C21 每轮 print 造成 cron 邮件风暴 | 低 | ✅ | `project.py:111`、`paths.py:45` | 有 mailer 的机器每 18min 一封信 | 五 |
| C22 `stat -p` 信息不足 | 低 | ✅ | `update_db.py:565` | 卡在 `running` 的 autoconf 不可见 | 五 |
| C23 `ALTER TABLE` 无异常兜底 | 低 | ✅ | `database.py:96` | 双进程首启新库，一个崩 | 七 |
| C24 `run_num` 语义已死 | 低 | ✅ | `project.py:247`、`update_db.py:345` | 魔法值 0/2，仅用于补 decosh | 七 |
| C25 遗留 `projects.db` 被打进 wheel | 低 | ✅ | `pyproject.toml` include、`config/alldb_init.py` | 死数据随包分发 | 五 |
| C26 `get_config_autoconf` 异常面过窄 | 低 | ✅ | `conf.py:get_config_autoconf` | 坏 YAML/None 值导致不可读失败 | 七 |

---

## 1. P0 详细条目

### C1 生成脚本与执行脚本之间无互斥，且写操作非原子

**证据**
- `_utils.py:23` `generate_shell` / `_utils.py:54` `decorate_shell` 均以 `open(shell, 'w')` **原地截断**后重写；
- `_utils.py:41/82` 在重写前 `glob.glob(shell + '.*')` 无差别删除 `.sign/.o/.e`；
- `autoconf_run` 在 **autoconf 锁**内调用 `generate_shell(autoconf.sh)`（`project.py:219`）与 `decorate_shell(work.sh)`（`project.py:248`）；
- 而"执行"一侧的互斥是 **run 锁**（`update_db.py:run()`），两把锁互不相干；
- `autoconf_launch` 的唯一挡板是 DB 里的 `pstat == 'run'`（`project.py:151`）。

**真实场景（按时间轴）**
1. 值班同事要排障，手动 `sh Analysis/work.sh` 或 `annoeva run -p X -w .../work.sh`；
2. 手动 `annoeva run` **不会认领 `pstat`**，DB 仍是 `-`（这是设计里的逃生门，不是 bug）；
3. 同期该项目 `autoconf` 为 `N`/`err`（刚 `rerun -a`、或上一轮 autoconf 失败在自动重试），cron 下一拍发射 worker；
4. worker 执行 `generate_shell` / `decorate_shell`，把 `work.sh` **原地截断重写**；
5. `sh` 是**按文件偏移增量读取**脚本的，正在执行的进程会从新文件的错误偏移继续解释——命令串位、参数错配，可能跑出完全不同的分析。

更普遍的一层：**"重新生成 work.sh"和"执行 work.sh"在架构上没有任何互斥原语**。`pstat` 只是 DB 里的一个字段，手动路径天然不写它。

**修法（两条都便宜，建议都做）**
1. 写入原子化：`generate_shell`/`decorate_shell` 先写 `xxx.tmp.<pid>`，`os.replace` 落盘；`glob(shell + '.*')` 的清理放到 replace 之后（避免先删后失败导致脚本丢失）。
2. 生成前互斥：`autoconf_run` 在 `generate_shell` 之前尝试获取该项目的 run 锁（或调用 `_find_running_worksh_pid(worksh)`），有人正在跑就**拒绝重生成**并把 `autoconf` 判为 `err`（附明确 stderr），而不是覆盖正在执行的脚本。

**验收**
- 单测：运行一个 `sleep` 型 work.sh 的同时调用 `decorate_shell`，断言 work.sh 的 inode 发生变化且执行进程的后续行为不受影响（原子替换）。
- 单测：`pstat='-'` 但 `_find_running_worksh_pid` 命中时，`autoconf_run` 不覆盖 work.sh。

---

### C2 `cron -m 2`（月度清理）与 `cron -m 1` 固定抢锁，会被整月跳过

**证据**
- `conf.py:82` `line1 = '*/18 * * * * ... cron -m 1'` → 触发分钟为 0/18/36/54，**包含 :00**；
- `conf.py:83` `line2 = '0 0 1 * * ... cron -m 2'` → 每月 1 日 00:00；
- `update_db.py:cron()` 中 mode 2 抢锁失败直接 `print + return`。

**推演**
两条 cron 在同一分钟触发，抢同一把 `cron.lock`；mode 1 一轮扫描通常要数分钟（含 `sleep(5)` 宽限，见 C13），因此 00:00 那一刻锁大概率被 mode 1 占着 → mode 2 打印 "skipping cleanup" 后退出，**下一次机会是下个月 1 日 00:00，仍然撞车**。实际表现：库里 `done/err` 的历史项目永远不清理，`stat` 列表越来越慢，最终命中 `stat` 的 "> 30 行只显示 info != N" 降级逻辑，历史记录彻底不可见。

**修法（任选其一，推荐 a）**
- a) 错开触发分钟：`7 3 1 * *`（凌晨 3:07，避开 `*/18`）；
- b) mode 2 用带超时的阻塞 `flock`（例如 30 分钟内重试），而不是立即放弃；
- c) 把 cleanup 折进 mode 1：用状态文件记录"上次清理日期"，每轮扫描前判断是否已跨天，跨天才执行。

**验收**
- 单测：模拟 mode 1 持锁，调用 `cron(2)`，断言 cleanup 仍然被执行（或在超时后重试成功）。

---

### C3 autoconf 自动重试无上限，且告警策略正好反了

**证据**
- `project.py:155` `claim_tb_value_sql(proid, 'autoconf', 'running', ['N', 'err'])` —— `err` 是**可再次认领**的状态，即每轮 cron 都会自动重试；
- `project.py:160` `retry_flags = ['--retry'] if self.autoconf == 'err'` —— 重试时告诉 worker "这是重试"；
- `project.py:262` `if value == 'err' and not retry: notify_error(...)` —— 重试产生的 err **不告警**；
- `project.py:318-324` `check_autoconf_stat` 的 `running → err` 用条件 UPDATE 的 `rowcount` 判定告警。

**推演（两条互斥的坏路径）**

| 失败形态 | 实际行为 |
|---|---|
| autoconf 程序正常退出但失败（配错 ptype、路径不存在、输入缺文件——**最常见**） | worker 自己收尾 `err` 且 `retry=True` 不告警 → 下一拍再发射 → **无限静默重试**，只在最初提醒过一次 |
| worker 自身崩溃（解释器坏了、依赖被 pip 升级删掉） | `check_autoconf_stat` 每轮把 `running → err` 判为一次跃迁 → **每 18 分钟一条 webhook**，一天 80 条 |

设计文档 `autoconf-worker-design.md` 声称"跃迁告警恰一次"、"与 work.sh 完全同构"，但：
- 重试会把状态重新置回 `running`，跃迁不变量被自己的重试机制破坏；
- work.sh 的 `err` 是**终态**（`at_sh_v2` 只认 `pstat == '-'`），autoconf 的 `err` 却是**可自动重入态**——这一条上两者并不"完全同构"。

**修法**
1. 增加 `autoconf_tries integer default 0` 列，认领时 `+1`；达到阈值（建议 3）后停止自动发射，`autoconf` 停在终态 `err`，只接受显式 `annoeva rerun -p X -a` 或 `annoeva autoconf -p X --force`。
2. 告警按 `(proid, stage)` 做 24h 去重（复用 `ALERT_STATE_PATH` 的 dedup 机制），并把 `autoconf_tries` 打进告警正文，让值班知道这是第几次。
3. 首次 err 无论 retry 与否都发一条（当前 `--retry` 抑制首次告警，导致"第一次失败静默"）。

**验收**
- 单测：连续 5 轮扫描，autoconf 恒失败 → 发射次数恰为 3，第 4 轮起不再发射；webhook 调用次数 ≤ 2。
- 单测：worker 连续崩溃 5 轮 → webhook 调用次数受 24h 去重约束为 1。

---

### C4 `_read_log_tail` 把整个 `.e` 读进内存

**证据**
`notify.py:55` `lines = f.read().splitlines()`，随后 `lines[-5:]`。

**推演**
生信流水线的 stderr 走到 GB 级是常态（`set -x`、工具刷屏、循环里打日志）。此时：
- wrapper 路径：`_execute_run` 在 `err` 时调用 `notify_error` → 读全文件 → 自身 OOM，**连带着 DB 收尾都做不完**；
- cron 路径：`check_work_stat` 判 `err` 后调用 → 扫描进程 OOM → 本轮剩余项目全部不处理。

一条烂日志能杀掉整轮扫描——这是"单点故障不应影响全局"原则的直接违反。

**修法**
按块从文件尾部读（例如 `seek(-16384, os.SEEK_END)` 读最后 16 KB，再按行切），或 `collections.deque(f, maxlen=5)`（后者仍是流式但会读完整个文件，只解决内存不解决 IO，不推荐）。

**验收**
- 单测：构造 200 MB 的 `.e`，断言 `_read_log_tail` 峰值内存 < 1 MB（可用 `tracemalloc`）且返回最后 5 行。

---

### C5 `kill_hook` 拿到的是未经身份校验的 pid

**证据**
- `database.py:237` `run_kill_hook(df.loc[0, "ptype"], projectid, df.loc[0, "workdir"], pid)` 直接传 DB 里的裸 pid；
- `update_db.py:321` 同样；
- 而紧随其后的本地 kill 是 `kill_worksh_tree(pid, worksh)`，**带完整身份校验**（`resolve_worksh_pid` + create_time 二次校验）。

**推演**
整个代码库最强调"pid 复用不得误杀"（B6/B8 的全部工作），唯独交给调度器的钩子绕过了校验。典型钩子是 `qdel` 包装：pid 已被复用、或 DB 里的 pid 属于上一轮已退出的 wrapper 时，钩子会按一个**无意义的 pid** 去映射/删除调度器作业，删到别人正在跑的任务。而本地 kill 因为校验不过而拒绝——最终状态是"别人的作业被删了，自己的没死"。

**修法**
先 `resolve_worksh_pid` 校验，只把**校验通过**的 pid 交给钩子；校验不过则不调用钩子并打印明确信息。钩子的调用顺序（先钩子后本地 kill）可以保留。

**验收**
- 单测：DB pid 指向无关进程（cmdline 不含 worksh），断言 `run_kill_hook` 未被调用。

---

### C6 身份判定是"token 相等"，不是"执行者身份"

**证据**
`_utils.py:241`：
```python
for arg in cmdline:
    if arg == worksh or arg == worksh_abs:
        return True
```
B6 修掉的是**子串**匹配，但 token 相等依然不是进程身份判定。

**推演**（集群上极常见的两个动作）
- 值班打开编辑器排查：`vim /path/Analysis/work.sh`
  - `check_work_stat` 的 `_find_running_worksh_pid` 命中 vim → 判定"流水线仍在运行" → **项目永远停在 `run`，且不告警**（sign 判定根本走不到）；
  - `annoeva delete/rerun` → `kill_worksh_tree` 找到 vim → SIGTERM 掉编辑器，未保存内容丢失。
- `tail -f /path/Analysis/work.sh`、`rsync ... work.sh`、`python analyze.py work.sh` 同理。

同样的问题存在于 `cmdline_matches_autoconf`（`_utils.py`）：任意含 `autoconf` token 且有相邻 `('-p', proid)` 的进程都算 worker。

**修法**
不比对裸 token，而是比对**执行者形状**：
- work.sh：`cmdline[0]` 的 basename ∈ `{sh, bash, dash}` 且最后一个参数 realpath == worksh；或 `annoeva run` 且存在相邻 `('-w', worksh)` 对；
- autoconf：`annoeva` 入口 + 相邻 `('autoconf', '-p', proid)` 三元组。

配套保留 realpath 归一与 cwd 解析（B6 已实现的 L2/L3 逻辑可整体复用）。

**验收**
- 单测：`['vim', worksh]`、`['tail', '-f', worksh]`、`['sh', worksh]`、`['annoeva', 'run', '-w', worksh]` 四种 cmdline，断言只有后两者返回 True。

---

### C7 crontab 写入不是原子操作，且不检查退出码

**证据**
`conf.py:115-120`：
```python
pipe = os.popen('crontab', 'w')
for line in newtable: pipe.write(line + '\n')
pipe.flush(); pipe.close()
```

**推演**
- 写入过程中断（Ctrl-C、SSH 断连、管道破裂）→ 用户 crontab 变成**半截表**；
- `crontab` 自身失败（权限、NIS/LDAP 后端不可用、磁盘满）→ `close()` 不返回、不抛、不提示 → **用户的全部定时任务被清空，而命令打印"成功"**；
- `crontab -l` 无 crontab 时返回码非 0（"no crontab for user"），当前代码不看返回码直接当空表处理——行为上恰好正确，但属于巧合而非设计。

这是整个工具链里**唯一一处"可能毁掉用户全局配置"**的代码，风险与收益完全不对等。

**修法**
```python
# 1) 备份：~/.annoeva/crontab.bak.<ts>
# 2) subprocess.run(['crontab','-'], input=table.encode(), check=False)
# 3) returncode != 0 → 打印 stderr + 明确提示备份位置，不宣称成功
```

**验收**
- 单测：mock 一个返回码为 1 的 crontab，断言 CLI 打印错误且提示备份路径。
- 单测：写入前存在备份文件。

---

### C8 旧配置追加默认块 → 重复 YAML key 静默清空用户配置

**证据**
`conf.py:54/59`（`__post_init__`）在检测到缺 `cronnode` 时，向已有文件**文本追加**整段：
```
cronnode: <host>
webhook:
  url:
autoconf:
  scrna: /path/example/autoconf
```

**实测（PyYAML 重复 key 取最后一个）**
```python
s = "webhook:\n  url: https://real-hook\nautoconf:\n  scrna: /real/autoconf\n"
s2 = s + "cronnode: mynode\nwebhook:\n  url:\nautoconf:\n  scrna: /path/example/autoconf\n"
yaml.safe_load(s2)
# {'webhook': {'url': None}, 'autoconf': {'scrna': '/path/example/autoconf'}, 'cronnode': 'mynode'}
```

**推演**
用户手写过 `annoeva.yaml`（只配了 `webhook` / `autoconf`，没写 `cronnode`），或从别处拷贝了一份 → 跑一次 `annoeva conf` →
- webhook URL 被空值覆盖 → **所有告警静默**；
- autoconf 路径被 `/path/example/autoconf` 覆盖 → **所有项目 autoconf 失败**，且（见 C3）失败路径的告警也被 C8 自己关掉 —— 两处叠加，故障完全不可见。

**修法**
`load → setdefault('cronnode', hostname) → 原子 safe_dump`；**永远不要往 YAML 里追加文本**。

**验收**
- 单测：已有 `webhook`/`autoconf` 的配置 + 缺 `cronnode`，跑完 `__post_init__` 后 webhook 与原 autoconf 值不变。

---

### C9 `query_record` 的 SQL 语义错误

**证据**
`database.py:207` `query = "SELECT * FROM projects WHERE ? = ?"` —— 两个占位符**互相比较**：
```python
read_sql("select * from t where ? = ?", params=('a','a'))  # 返回全部行
read_sql("select * from t where ? = ?", params=('a','b'))  # 返回 0 行
```

**推演**
当前无调用者（已 `grep` 确认），但函数名与签名都在暗示"按字段查询"，后续任何人接上它都会拿到全表并据此做删除/重跑决策。属于**待引爆的地雷**，不是"暂未使用"。

**修法**
改为 `WHERE {key} = ?`（`key` 已在 `VALID_COLUMNS` 白名单内），或直接删除该函数。

**验收**
- 单测：`query_record('proid', 'A')` 只返回 1 行。

---

### C10 cronnode 校验失败是"静默死亡"

**证据**
- `update_db.py:161` `if node and str(node) != socket.gethostname(): print(...); return False`；
- `update_db.py:cron()` → `sys.exit(1)`；
- `eva.py:168` 仅在 `annoeva conf` 时做同样校验，`main()` 里的自动注册已注释。

**推演**
这是整套系统最可能的"全站停摆"入口，且没有任何信号：
1. `cronnode` 写成短名、`socket.gethostname()` 返回 FQDN（或反之）→ 永远不相等；
2. 配置文件从 A 节点拷贝到 B 节点；
3. 按 B5 的建议把 `ANNOEVA_HOME` 指向节点本地盘，但 **crontab 行里没带这个环境变量** → cron 用的是 `~/.annoeva` 这个**另一个空库**（见 C11 的延伸）。

后果：cron 每 18 分钟 `exit 1`，`print` 到 cron 的 stdout；现代机器普遍没有 mailer → **无人知晓**。`annoeva stat` 也看不出异常（它只读 DB）。

**修法（三条一起上）**
1. hostname 归一化比较：短名对短名、`casefold()`、双向包含；
2. 拒绝执行时走 `notify_text`（带 1h 去重），而不是只 print；
3. `cronlist.add_cron` 把 `env ANNOEVA_HOME=<当前解析值>` 写进 crontab 行，并在文档中明确"指向本地盘 = 绑定节点，换节点须重建 crontab"。

**验收**
- 单测：`cronnode: node01` vs `socket.gethostname() == 'node01.cluster'` → 允许执行。
- 单测：不匹配时 `notify_text` 被调用一次（去重后第二次不调用）。

---

### C11 没有"死人心跳"（dead-man's switch）

**证据**
- `update_db.py:42` `_maybe_alert_stall` **只在锁被别人占着时**调用（`cron -m 1` 拿不到锁的分支）；
- `update_db.py:31` `_write_heartbeat` 在项目循环体内按 phase 写，**0 个项目的健康扫描根本不写心跳**；
- `_write_heartbeat` 用 `open(..., 'w') + json.dump` 非原子写；`_maybe_alert_stall` 的 `json.load` 读到半截会落入 `except` 静默跳过。

**推演**
现有停摆告警的前提是"**有一个活着的进程持着锁但卡住了**"。真正致命的三种情况全部测不到：
- crontab 被谁删掉了；
- 重建 venv 后 `sys.executable` / console script 路径失效（`get_annoeva_cron_cmd` 写死的是绝对路径）；
- C10 的 cronnode 不匹配。

此时所有项目冻结在最后状态，`stat` 显示一切"正常"（`run` 的在跑、`-` 的在等），**没有任何信号**。

**修法**
1. `_write_heartbeat('', 'pass_start')` / `('', 'pass_end')`：扫描开始与结束各写一次（原子替换），0 项目也写；结束时记录本轮耗时与项目数，天然成为性能埋点（C12/C13 的规模决策依据）。
2. `annoeva stat`（列表与详情）读取 `last_scan.json`，超过 `3 × 周期`（54 分钟）就在表头红字警告"cron 已 N 小时未成功扫描"。
3. 可选：`cron -m 2` 也检查心跳（月度粒度太粗，只作兜底）。

**验收**
- 单测：空库扫描后 `last_scan.json` 存在且 `phase == 'pass_end'`。
- 单测：心跳 3 小时前 → `stat` 输出包含警告行。

---

## 2. P1 条目

### C12 每项目最多 3 次全进程表扫描

`project.py:428`（`_find_running_worksh_pid`）、`project.py:458/478`（一轮内两次调用）、`project.py:277`（`_autoconf_worker_alive` 全表兜底）。
每项目每轮最多 3 次 `psutil.process_iter(['pid','cmdline'])`；`cmdline` 是逐进程 syscall，AccessDenied 频繁。300 项目 × 3000 进程 × 3 ≈ 270 万次 proc 读取/轮，在登录节点上是分钟级开销，且全部发生在**持有全局 cron 锁**的窗口内。

**修法**：每轮开头构建一次 `pid → cmdline` 索引（或 `list of (pid, cmdline)`），作为参数向下传；`Project` 的方法签名加 `proctable=None` 默认回退到现行为（保持测试兼容）。

### C13 每陈旧项目 `sleep(5)` 且持全局锁

`project.py:317`（autoconf）、`project.py:474`（work）。
一台机器重启后，若同时有 N 个项目的 `autoconf='running'`，扫描要串行睡 `N × 5s`；100 个项目 = 8 分钟纯 sleep，加上 C12 的进程表开销，扫描可轻易超过 18 分钟周期 → 后续 tick 全部因抢不到锁而跳过 → 系统进入"每 18 分钟只做一点点"的退化状态。

**修法**：两阶段处理——先对全部候选做探测，统一 `sleep` 一次，再统一判定。语义等价（宽限期本就是为了覆盖"sign 刚写、进程刚退"的窗口，不是每项目独立的 5 秒）。

### C14 claim 与 pid 写入非原子

`project.py:369` 先 `claim pstat '-'→'run'`，`project.py:401` 才在 Popen 之后写 `pid`。
秒级失败的流水线（缺解释器、work.sh 语法错）会在父进程写完 pid 之前就执行完收尾 UPDATE：`WHERE proid=? AND pstat='run' AND pid=?` 的 `pid` 还是旧值 → `rowcount=0` → 不 finalize、不发告警。最终靠下一轮 `check_work_stat` 从 sign 判定收敛，**最长延迟一个周期（18 分钟）**，且 err 告警来自另一条路径。

**修法**：把 `pstat` 认领挪进 wrapper（wrapper 自己知道 `getpid()`），`at_sh_v2` 只负责 Popen。flock 已经保证互斥，claim 退化为幂等保险。这样"认领"和"pid"天然同一条 UPDATE。

### C15 `kill_worksh_tree` 布尔返回值把三种情况混在一起

`_utils.py:323` 返回 `bool`：`True` = 杀了 / 已经没了；`False` = 没找到 **或** 校验不过。调用方（`database.py:243`、`update_db.py:328`）只能再用 `psutil.pid_exists(旧pid)` 兜底 → **重启后 pid 被无关进程复用时，`delete`/`rerun` 永久拒绝执行**，提示"无法终止……请人工排查 pid"，而实际上根本没有 pipeline 在跑。

**修法**：改为三态 `Enum(KILLED, NOT_RUNNING, FAILED)`；`NOT_RUNNING` 直接继续删除/重跑，只有 `FAILED` 才中止。

### C16 `/bin/sh` 执行 `#!/bin/bash` 脚本

`update_db.py:457` `Popen(['/bin/sh', worksh])`、`project.py:231` `Popen(['sh', shell])`，而 `generate_shell` / `decorate_shell` 写出的头是 `#!/bin/bash`（`_utils.py:46/87`）。
用户 autoconf 程序生成的 work.sh 只要含 `[[ ]]`、数组、`pipefail`、`source <(...)`，在 Ubuntu 的 dash 下直接语法错——而这类脚本通常是由公司其它流水线模板生成，作者默认 bash。

**修法**：统一 `/bin/bash`（或 `os.environ.get('SHELL', '/bin/bash')`），并把生成头与实际执行器对齐；若坚持 `sh`，则生成头改 `#!/bin/sh` 并在文档中声明限制。

### C17 写侧未指定 encoding

`_utils.py:23/54` 的 `open(shell,'w')` 未指定编码，而读侧 `decorate_shell` 明确用了 `encoding='utf-8'`。
现代 Linux 的 C/POSIX locale 会被 PEP 538 强制转 UTF-8，但显式设置了 `LANG=zh_CN.GBK` / `LANG=en_US.ISO-8859-1` 的机器上，写入含中文的 `content` 会 `UnicodeEncodeError`（被 `autoconf_run` 捕获 → 项目恒 `err`）或写成乱码（work.sh 里出现非法字节）。生信场景中文路径/中文注释很常见。

**修法**：两端都显式 `encoding='utf-8'`；顺带 `notify._read_log_tail` 已经做了，保持一致。

### C18 info/data 只判"存在"，不判"完整"

`project.py:114/128`：`os.path.isfile()` 即置 `Y`。
真实流程是"scp 上传 info.xlsx"——扫描恰好落在传输中途会看到 0 字节/半截文件 → `info='Y'` → autoconf 读到坏表 → 项目 `err` → 用户必须 `rerun -a`。数据侧同理（`Filter/GO.sign` 可能先于数据就位被创建——文档已提醒，但系统不做任何校验）。

**修法（低成本，契合现有状态机）**：置 `Y` 前要求 `size > 0` **且** `mtime` 早于本轮扫描开始时间（即"存在已超过一个周期"）。18 分钟的扫描间隔让这个条件几乎零代价，却能整类消除"半截上传"事故。若不想加列，可用 `mtime` 与心跳时间比较；需要持久化的话加一列 `info_seen_ts`。

### C19 workdir 去重是"先查后插"，且只比 workdir

`database.py:120-131`。
- 两个并发 `annoeva addproject` 都能通过检查（没有唯一索引兜底）；
- 只比较 `workdir` 的 realpath，未比较 `f'{workdir}/Analysis'` 的 realpath。两个项目目录把 `Analysis` 软链到同一个共享目录时，去重检查通过，但两条流水线会写同一个 `work.sh`。

**修法**：`workdir` 加 UNIQUE 索引（能挡住完全相同路径的并发插入）；去重比较改为 `<workdir>/Analysis` 的 realpath（若存在），否则退回 workdir。

### C20 删除/重跑不处理活着的 autoconf worker

`database.py:224-243`（delete）、`update_db.py:310-331`（rerun）只对 `pstat == 'run'` 的 work.sh 做 kill。
第四批把 autoconf 变成独立进程后，`autoconf='running'` 的项目可能正有一个 worker 在跑：`delete` 掉项目行之后，worker 仍会跑完 autoconf.sh、写 `Analysis/autoconf.sh.*`、甚至重新生成 `work.sh`；随后 `finalize_autoconf_sql` 因为行不存在而无副作用——**功能上安全，但资源与目录状态上是一颗延时炸弹**（新项目若复用该目录会被上一轮遗留的产物污染）。

**修法**：`delete`/`rerun` 时用 `cmdline_matches_autoconf` 查 worker，先 `run_kill_hook` 再组杀；顺序与 work.sh 一致。

### C21 每轮 print 造成 cron 邮件风暴

`project.py:111`（缺子目录）、`paths.py:45`（NFS 警告）、`database.py` 多处 `print`。
crontab 行没有重定向，凡是 print 都会变成 cron 邮件。一个"缺 Analysis 目录"的项目会让值班**每 18 分钟收一封信**，直到有人处理——噪声会掩盖真正重要的告警。

**修法**：`sys.stdout.isatty()` 为假时静音常规提示；真问题走 webhook（C3 的去重机制）与心跳。

### C22 `stat -p` 信息不足

`update_db.py:565` 只输出 proid/ptype/workdir/pid/`.e` 路径。
第四批之后，卡住的项目最常见的形态是 `autoconf='running'` 且 worker 已死或 sign 已写但状态没收敛。当前 `stat -p` 看不到 `autoconf`、`conf_pid`、`autoconf.sh.e`，也无法判断"到底哪一环没走完"。

**修法**：补 `autoconf` / `conf_pid` / `run_num` / 最后扫描时间（C11）；`err` 时直接打印对应 `.e` 的最后几行（复用 C4 修好后的 tail 实现）。

### C23 `ALTER TABLE` 无异常兜底

`database.py:96`。`PRAGMA table_info` 检查与 `ALTER` 之间不是原子的：两个进程同时首次打开**新库**（cron 与手动命令撞上）时，一个会拿到 `duplicate column name: conf_pid` 并抛 `sqlite3.OperationalError` → 整个 CLI 崩掉。

**修法**：`try: ALTER ... except sqlite3.OperationalError: pass`（幂等迁移的标准写法）。

### C24 `run_num` 语义已死

`update_db.py:345` 重跑写死 `2`，`-a` 分支再写回 `0`；唯一消费点是 `project.py:247` 的 `if self.run_num == 0: decorate_shell(worksh)`。
这个分支的实际效果是"首次 autoconf 成功后补一次 decosh"——而 decosh 已经内嵌在 autoconf.sh 的链尾，且 `_execute_run` 每次都会 `decorate_shell`。三处重复保险，其中两处依赖一个语义已死的字段。

**修法**：要么把 `run_num` 做成真计数器（每次发射 `+1`，`stat` 里展示，排障时有用），要么删列删分支，保留 `_execute_run` 里那一处幂等自愈即可。

### C25 遗留 `projects.db` 被打进 wheel

`pyproject.toml` 的 `include` 里有 `annoeva/config/*.db`，仓库根目录与 `annoeva/config/` 各有一个 **0 行、来自 0.1.1** 的 `projects.db`（`git ls-files` 可证），并被跟踪。
当前内容是空的（已核查，无数据泄漏），但：① 每次 `pip install` 分发一份死数据；② `config/alldb_init.py` 仍用相对路径 `SQLiteDB(dbpath='projects.db')`，任何人执行它都会在当前目录造库——与 B17 的"单一路径来源"原则直接冲突。

**修法**：`git rm` 两个文件、`.gitignore` 加 `*.db`、从 `include` 移除、删除（或改造）`alldb_init.py`。

### C26 `get_config_autoconf` 异常面过窄

`conf.py:get_config_autoconf`：只捕 `FileNotFoundError`。
YAML 语法错误 → `yaml.YAMLError` 裸抛 → `autoconf_run` 在 `try` 之外调用它 → worker 带 traceback 崩溃 → 靠 `check_autoconf_stat` 收敛为 `err`，但 stderr 里只有一段 Python 栈，值班看不出"配置文件坏了"。配置值为 `None` 时会拼出 `['None', '-in', ...]` 这种诡异命令。

**修法**：捕获 `yaml.YAMLError` 并转为 `err` + 可读 stderr；返回值非字符串直接判 `err`，附原始配置值。

---

## 3. 已经做对、不要在后续重构中丢掉的

1. **状态收敛的证据链**：sign 文件 + 进程探测 + 5s 宽限 + 复查 DB + 条件 UPDATE 归属守卫——四条证据互相补位，任何一条单独失效都不会卡死。第四批把 autoconf 完全照抄这套是正确的。
2. **认领 + per-proid flock 双层防重**（`claim_tb_value_sql` + `LOCKS_DIR/<proid>.lock`），以及 `conf_pid` / `pid=getpid()` 的归属守卫——这是防止"旧 worker 复活覆盖新状态"的关键，别为了省事合并掉。
3. **通知层隔离**：`notify_text` 5s 超时、异常全吞、平台自适应 payload、仅跃迁告警——方向正确（问题只在跃迁判定本身，见 C3）。
4. **路径单一来源** `paths.py`、`cwd=` 取代 `os.chdir`、argv 列表取代 shell 字符串、`shlex.join` 转义——B1/B7/B12/B17 的成果应当作为后续改动的硬约束。
5. **不写日志到 DEVNULL**（wrapper.log + 1MB 轮转）与 autoconf 日志按时戳归档（10 份上限）——排障友好度提升明显。

---

## 4. 建议实施顺序（batch 5 / 6 / 7）

| 批次 | 内容 | 理由 |
|---|---|---|
| **五（止血，1 个 PR 可收）** | C10、C11、C7、C8、C9、C1、C4、C16、C17、C18、C21、C22、C25 | 全是小改动、互相独立，消除"静默死亡""配置被清空""脚本被覆盖""日志 OOM"四类整类事故 |
| **六（安全）** | C5、C6、C15、C20 | 唯一涉及误杀/永久卡 `run` 的一组，需单独 PR + 回归用例，改完要让 `delete`/`rerun` 的失败语义可解释 |
| **七（规模与整洁）** | C12、C13、C14、C19、C23、C24、C26 | 只在项目数上百后才痛；先靠 C11 的 pass 耗时埋点收集数据，再决定是否值得做两阶段扫描 |

版本建议：五 → `1.4.1`；六 → `1.5.0`；七 → `1.6.0`（若期间要发 autoconf 状态机调整，则并入 2.0.0）。

---

## 5. 测试缺口（对应上面的高危区）

现有 93 个用例覆盖了 claim/flock/sign/kill 身份/通知格式，但以下四类**恰好是本文 P0 的落点**，无任何覆盖：

1. `cleanup_old_projects` 与 `cron -m 1` 的**调度冲突**（C2）——可用假时钟 + 预占锁模拟；
2. `crontab` **写失败/中断**的回滚与报错（C7）——mock `subprocess` 返回码；
3. **GB 级 `.e`** 的读取内存（C4）——`tracemalloc` 断言；
4. **陈旧 pid**（被无关进程复用）下的 `delete` / `rerun`（C15）——构造 `pid_exists=True` 但 cmdline 不匹配。

另有两条值得补：
5. autoconf **重试上限与告警次数**（C3）——这是唯一"跑起来才暴露、且会持续很久"的行为；
6. 配置**合并而非追加**（C8）——回归成本极低（见本文件给出的 PyYAML 复现片段）。

---

## 附：本文用到的三处实证

1. **PyYAML 重复 key 取最后一个** → C8（片段见正文）。
2. **pandas `read_sql` 对 NULL 的 dtype**：text 列 → `None`，integer 列 → `NaN`。`Project.from_series` 对 `run_num`/`conf_pid` 已用 `isdigit()` 兜底，`pid` 走 `int()` + `except` 兜底——这三个字段是安全的；但 `worksh`/`workdir` 若为 NULL，`x or f'...'` 会**保留 NaN 而非回退**（`nan` 为真值），后续 `os.path.abspath(nan)` 抛 `TypeError`。当前所有入口都会在 launch 时写入 `worksh`，故不单列为条目；建议在 `from_series` 里统一做一次 `pd.isna → None` 规整，作为防御性加固。
3. **`SELECT * FROM projects WHERE ? = ?`**：两参数相等时返回全表，不等时返回空 → C9。
