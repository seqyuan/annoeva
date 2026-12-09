# annoeva 代码审查 v2.2.0（2.1.1 + 2.2.0 两批落地复验）

- 日期：2026-12-09
- 基线：工作树 `ca72711`（2.2.0 batch）+ `634064d`（2.1.1 hotfix）
- 前序：`code-review-v2.1.0.md`（D1–D14）→ `code-review-v2.1.0-response.md`（全采纳，仅修正 D3 措辞）
- 本文编号 **E1–E10**
- 测试基线：**159 passed**（`test_211.py` 11 项 + `test_220.py` 10 项新增）

---

## 0. 结论

**两批的实施质量高于前几轮。** 上一轮 D 系列里"诊断对、药方对"的部分全部落到位，且落地方式比我的草案更严谨：

- **D5** 的 `_annoeva_subcmd` 比我给的原型多覆盖了一类**真实形状**——shebang 脚本的 `[python, /prefix/bin/annoeva, run, ...]`（我的草案只想到 `python -m`）。这是我漏掉的，实测确认 console script 走的就是这条路径。
- **D1** 从 `_dedup_allow` 单一函数拆成 `_hit/_record/clear` 三个语义清晰的动词，"配额只在发送成功后消耗"与"状态跃迁即清 key"两个不变量各自独立可测，比我提的改法干净。
- **D4** 把拒绝路径改成"什么都不做"（不轮转、不写日志、直接 finalize），并配了 `glob(autoconf_*.e) == []` 的断言——这正是"防御机制必须定义 N 连发时的行为"的样板。
- **D7/D10/D11/D12/D13** 都是一次性正确，没有副作用。
- **D8/D14** 把"采了不用的数据"真正接到了值班每天都会看的 `stat` 上。

**但有 2 个必须处理的问题，1 个发版层面的硬缺口：**

| 级别 | 条目 |
|---|---|
| **发版阻塞** | E1 版本号没 bump：`pyproject.toml` / `__init__.py` 仍是 **2.1.1**，最新 tag 是 `v2.1.1`，而代码已是 2.2.0 内容 |
| **高（安全）** | E2 D6 把 `pid` 的"缺省值"定为 **0**，而 `0` 在 `kill(2)` 里是"整个进程组" |
| 中 | E3 D4 拒绝路径的告警正文指向**上一轮**的 `.e`，内容与原因自相矛盾 |
| 中 | E4 D2 去掉 `shell=True` 后，`crontab` 不在 PATH 时 `annoeva conf` 抛 FileNotFoundError |
| 低 | E5–E10（dedup 竞态与两处漏清、`*/N` 取值约束、`no crontab` 文案依赖英文、死 import、SIGKILL 后无条件 KILLED、stat 的 None 展示） |

---

## 1. 逐条复验（2.1.1 + 2.2.0）

| 条目 | 落地位置 | 复验结论 |
|---|---|---|
| D1 去重语义 | `notify.py:113-190`、`project.py:298`、`update_db.py:402/536` | ✅ 三处修法全到位：判定前置于 text 构造、成功才记账、rerun/done/Y 清 key。测试 `test_send_failure_does_not_consume_quota` / `test_rerun_clears_dedup_so_new_failure_alerts` / `test_done_clears_dedup` 覆盖了边界 |
| D2 crontab 读失败 | `conf.py:90-97` | ✅ 逻辑正确；`shell=True` 也清零了。⚠️ 两处副作用见 E4/E7 |
| D3 阈值常量 | `paths.py:30`、`update_db.py:31/595`、`conf.py:108` | ✅ 单一来源，三方共用；`test_one_period_old_heartbeat_does_not_alert` 正是缺的那个边界用例 |
| D4 轮转顺序 | `project.py:211-221` | ✅ 拒绝路径零副作用，测试断言"根因日志保留 + 不占历史槽位"。⚠️ 告警正文见 E3 |
| D5 argv 锚定 | `_utils.py:233-255/297/320` | ✅ **超出我的草案**（补了 shebang 形状）；10+6 条表驱动用例写死了期望值 |
| D6 钩子契约 | `database.py:232`、`update_db.py:355`、`conf.py:189-203` | ⚠️ 方向完全正确（无条件调用、pid 降级为提示），**但缺省值 0 是危险哨兵 → E2** |
| D7 getsize 竞态 | `project.py:131-136` | ✅ |
| D8 心跳数据展示 | `update_db.py:583-597` | ✅ 恒显"最后扫描 / 项目数 / 耗时"，C12/C13 的决策数据终于可见 |
| D9 NFS 警告通道 | `paths.py:53-70` | ✅ cron 侧改走 24h 去重 webhook；懒 import 避免环 |
| D10 crontab 去重 | `conf.py:118-142` | ✅ 标记行 + legacy 行共存只留一条；`changed` 计算正确（第二条标记行触发重写并丢弃） |
| D11 残留 sign | `update_db.py:491-497` | ✅ |
| D12 ANNOEVA_HOME 归一 | `paths.py:14-17`、`conf.py:105-107` | ✅ 在 `paths` 导入时就 abspath，`DB_PATH` 等后继常量自动继承；crontab 用归一值 |
| D13 IntegrityError 区分 | `update_db.py:285-291` | ✅ `'workdir' in str(e)` 与 sqlite 的 `UNIQUE constraint failed: projects.workdir` 匹配 |
| D14 err 可见性 | `update_db.py:646-654` | ✅ 用 `conf_stde` 的 mtime，零 schema；D4 修好后该路径恒指向当前 `.e` |
| C26 坏 YAML 可读化 | `conf.py:242-258`、`project.py:226-236` | ✅ 异常转成 `ValueError` 并由 worker 写进 `autoconf.sh.e`，不再是 wrapper.log 里的裸 traceback |

**关于 D3 的措辞修正**：回应里指出"任何一次抢锁都必然误报"言过其实——正确表述是"**竞争窗口**内必然误报（败者读到上一轮 `pass_end`、胜者尚未写 `pass_start`）"。接受这个修正，我上轮的表述确实把"逐阶段刷新心跳"这个中间态漏掉了。阈值改 2× 周期后窗口被覆盖，结论不受影响。

---

## 2. 必须处理

### E1【发版阻塞】版本号没 bump：代码是 2.2.0，版本号还是 2.1.1

**证据**
```
pyproject.toml:7        version = "2.1.1"
annoeva/__init__.py     __version__ = "2.1.1"
git tag --sort=-creatordate | head -1   →  v2.1.1
python -c "import annoeva; print(annoeva.__version__)"  →  2.1.1
```
而 `ca72711` 的提交信息与 `docs/code-review-v2.1.0-response.md` 都写着 2.2.0，`git log` 里也**没有** `Release v2.2.0` 这个提交（2.1.1 有 `1d82d39 Release v2.1.1`）。

**后果（按真实发版流程推演）**
1. `annoeva --version` / `annoeva version` 会对用户报 **2.1.1**——而 D5/D8/D9/D12/D13/D14 全在里面，排障时"你装的是哪个版本"直接失真；
2. `poetry build` 产出的 wheel 是 `annoeva-2.1.1-py3-none-any.whl`；PyPI 上 2.1.1 已发布 → `poetry publish` 被拒（或需要 `--skip-existing` 才会"静默成功"）；
3. `pub2pypi.yml` 由 **tag** 触发，没有 `v2.2.0` tag 就不会有任何 2.2.0 产物；
4. 若有人 `git checkout` 到该提交后重新打包发布，会把 2.2.0 的内容**覆盖成 2.1.1**，历史上再无法区分两者——这是最难修复的一类错误。

**修法**：按既定流程补 `Release v2.2.0` 提交（双处版本号 → commit → annotated tag → push → `gh release create`）。清单一句话：*两批代码都已完成，唯独发版动作没做*。

**验收**
- `python -c "import annoeva; print(annoeva.__version__)"` == `poetry version -s` == `2.2.0`；
- `git tag --points-at HEAD` 含 `v2.2.0`；
- `pip download annoeva==2.2.0` 可见。

---

### E2【高】D6 把 `pid` 缺省值定为 0 —— `0` 在 `kill(2)` 里是"整个进程组"

**证据** `database.py:232`、`update_db.py:355`

```python
verified = resolve_worksh_pid(pid, worksh)
run_kill_hook(ptype, proid, workdir, verified or 0)     # ← 无本地进程时保证传 0
```
`conf.py:202`：`argv = shlex.split(str(hook)) + [str(proid), str(workdir), str(pid)]`

**推演（这正是 D6 想覆盖的 SGE 孤儿场景）**
节点重启后 `pstat='run'`、本地无进程、集群作业还在跑 → 值班执行 `annoeva delete -p X` → 钩子被调用，第 3 个参数是 `0`。

用户侧的钩子几乎必然是这种写法（现有的 `kill_hook` 文档就是这么引导的：拿到 pid 去清进程）：

```sh
#!/bin/sh
qdel $3      # 或 kill -TERM $3
```

- `qdel 0`：SGE 作业号从 1 起，报错退出 → 钩子返回非 0 → 只打印警告，孤儿作业留在原地（**D6 的目标落空**，但至少无害）；
- `kill -TERM 0` / `kill -9 0`：POSIX 语义是"发给**与发送者同进程组的所有进程**"。本机实测：

```
parent pgid: 15642 | hook child pgid: 15642
same process group (=> 'kill 0' inside hook hits the annoeva process): True
```

  即钩子会把自己的进程组整组杀掉——**连同正在等待它返回的 `annoeva delete`/`annoeva rerun` 进程**。`subprocess.run(argv, timeout=60)` 没有 `start_new_session`，父进程无保护。值班看到的是"命令被莫名杀掉，项目没删掉"，而且没有任何日志解释原因。

**根因是"哨兵值"选错**：`0` 不是一个合法 pid，但它在 `kill` 家族里是有特殊含义的**合法参数**。凡是"传给外部程序的 pid"都不能用 0 表示"没有"。

**修法（任选，推荐 a）**
- a) **传空串** `''`：`kill ''` / `qdel ''` 都只是报错；钩子侧 `[ -n "$3" ] || exit 0` 即可跳过；
- b) 改成 `--pid=<pid>` 命名参数，缺省时不传该参数（钩子必须自己判空）；
- c) 保持位置参数但传 `-`（POSIX 工具普遍视为"无效"）。

配套：`run_kill_hook` 的 docstring 与 README 必须写明"**pid 可能为空，禁止直接交给 kill/qdel**"，并给一个 10 行的参考钩子；`test_hook_called_with_pid_zero_when_no_local_process` 改成用空串，且**新增一条用例：钩子对空 pid 必须安全退出**。

**验收**
- `test_hook_called_with_no_local_process`：断言第 3 个参数为空串（或不存在），且钩子以 0 退出；
- 参考钩子在 `pid` 为空时只做 `echo` 并不调用任何 kill/qdel。

---

## 3. 应处理

### E3【中】D4 拒绝路径的告警正文指向"上一轮"的 `.e`，与原因自相矛盾

**证据** `project.py:211-221`

```python
if self._find_running_worksh_pid(worksh):
    print(...)                                     # 只进 wrapper.log，cron 侧看不见
    if sqldb.finalize_autoconf_sql(self.proid, 'err', os.getpid()):
        if not retry:
            notify_error(..., conf_stderr)          # conf_stderr = autoconf.sh.e（上一轮的内容）
```
D4 刻意让拒绝路径"不产生任何日志"，这是对的；但 `notify_error` 仍然去读 `autoconf.sh.e`——此时它是**上一次真实失败**的日志（没有被轮转掉）。于是值班收到的告警写着"阶段: autoconf"，正文却是另一件事的 stderr，唯一说明真相的 `print` 落在 `Analysis/wrapper.log` 里。

触发条件很窄（首次尝试就撞上手动 run，`retry=False`），但告警内容错误比不告警更糟——它会把人引向错误的排查方向。

**修法**：`notify_error` 增加一个可选 `note` 参数（替换 `--- stderr 末尾 ---` 段），拒绝路径传 `note='work.sh 正在执行，已跳过本次 autoconf（不影响既有配置）'`；或者对拒绝路径**不告警**（它是可自愈的瞬态，下一轮会自动重试）。

### E4【中】`crontab` 不在 PATH 时，`annoeva conf` 抛 FileNotFoundError

**证据** `conf.py:90` 去掉了 `shell=True`（D2 的正确方向），但 `Popen(['crontab','-l'])` 在二进制缺失时抛异常：

```
Popen missing binary -> FileNotFoundError [Errno 2] No such file or directory: 'crontab-xyz'
```

原来是 `shell=True` → 返回码 127 → 走"空表"逻辑（错，但不会崩）。现在 `annoeva conf` 会带着 traceback 死掉。

**真实场景**：容器镜像、精简计算的登录节点、`cronie` 未安装的机器。用户只是想看 `annoeva conf` 输出的配置路径，结果拿到一个 Python 栈。

**修法**：`try: ... except (OSError, FileNotFoundError): sys.stderr.write('未找到 crontab 命令，跳过定时任务注册\n'); return`。

### E5【低】dedup 的两处漏清 + 读改写竞态

1. **漏清**：`check_work_stat` 判 `done`、`check_autoconf_stat` 判 `Y` 时不清 key（只有 `_execute_run` 的 `done` 与 `_finalize_autoconf` 的 `Y` 清了）。两条路径当前**不可达**（`done`/`Y` 之后要再失败必须经过 `rerun`，而 `rerun` 会清），属于对称性缺口，补上更稳。
2. **竞态**：`_dedup_record`/`dedup_clear` 都是「读 JSON → 改 → 写 JSON」。worker 与 cron 同时操作时可能丢更新：丢 key → 多一条重复告警（安全方向）；但 worker 在 `rerun` 清 key **之后**才完成 `_dedup_record`，会把刚清掉的 key **复活** → 后续 24h 的真实失败被吞（不安全方向）。概率极低（需要发送在途时恰好 rerun），若要收口，加一个 `flock(NOTIFY_DEDUP_PATH + '.lock')` 即可。

### E6【低】`*/{SCAN_INTERVAL_SECONDS // 60}` 没有取值约束

`conf.py:108`。当前 1080s → `*/18`，正确。但常量一旦被改成 `5400`（1.5h）→ `*/90`，cron 的分钟字段只有 0–59，**整行被 cron 忽略**（或报错）——系统会静默停止扫描，而 `stat` 的 `_warn_stale_scan` 恰好在 3×周期后才提醒。改成 `1500`（25min）→ `*/25` 是合法的，但语义是 0/25/50 然后跳 10 分钟。

**修法**：在 `paths.py` 里加一行断言或注释 `# must divide 60 and be < 60`，并在 `cronlist.add_cron` 里对 `SCAN_INTERVAL_SECONDS % 60 != 0 or >= 3600` 直接报错拒绝写 crontab。

### E7【低】D2 的 `no crontab` 判定依赖英文文案

`conf.py:94` `b'no crontab' not in erroutput.lower()`。cronie 的 `crontab: no crontab for user` 在部分发行版会走 gettext（`LANG=zh_CN.UTF-8` 时可能是中文）。此时**首次安装（本就没有 crontab）会被判为"读失败"并中止**——安全方向（不会毁表），但用户会卡在"为什么注册不上定时任务"。

**修法**：放宽为"returncode != 0 且 stdout 为空 且 stderr 命中 `no crontab|没有 crontab`"，或在提示里直接附上原始 stderr（已经附了，够用）+ 一个 `--force` 逃生门。至少在当前提示里加一句"若本机确实没有 crontab，请手动执行 `crontab -e` 后重试"。

### E8【低】死 import 与新出现的未用符号

`python -m pyflakes annoeva` 本轮新增（或本轮后才变成无用）的：

```
annoeva/db/project.py:11      'decorate_shell' imported but unused   ← C24 删调用后遗留
annoeva/db/update_db.py:18    'KILLED', 'NOT_RUNNING' imported but unused
annoeva/db/update_db.py:11    'time.sleep' imported but unused        （旧）
annoeva/db/update_db.py:10    'pathlib.Path' imported but unused      （旧）
annoeva/config/conf.py:12-13  'Optional' 未用、'Path' 重复 import     （旧）
annoeva/_utils.py:13,16       'Path' 未用、'os' 重复 import           （旧）
```

清理一轮即可；建议把 `pyflakes annoeva` 加进 `test.yml`（`--select=F` 级别 `>= error` 之外的 F401/F811 可以先 warn 不 fail），否则每轮都会重新长出来。

### E9【低】`_kill_verified` 在 SIGKILL 之后仍无条件返回 `KILLED`

`_utils.py:405-416`：等 2 秒 → `killpg(SIGKILL)` → `return KILLED`。D 状态（NFS 不可中断）进程收到 SIGKILL 也可以不立即消失，此时 `delete`/`rerun` 会继续往下走（改库/删行），而进程还在。D6 补回了调度器钩子，实际风险已降低；若要彻底，最后再 `killpg(pgid, 0)` 判一次，失败返回 `FAILED`。**附带的性能小账**：僵尸成员会让 `killpg(pgid, 0)` 一直成功，所以这个方法对 session leader **恒定耗时 2 秒**——`delete`/`rerun` 的交互延迟有一半来自这里。

### E10【低】`stat` 把 SQL NULL 直接印成 `None`

`update_db.py:640` `conf_pid: {status.get('conf_pid')}` → 空值打印 `conf_pid: None`（`worksh` 那行有 `or` 兜底，`conf_stde` 也有，唯独 `conf_pid` 没有）。一行 `or '-'` 即可。

---

## 4. 测试评价

**这轮的测试是整个项目里质量最高的一批**：`test_211.py` 11 项 + `test_220.py` 10 项，全部是"一条修复 → 一个可证伪的断言"，且抓到了三个我没想到的实现细节：

1. `test_220.py` 的 shebang 形状用例——把我的 D5 草案里的漏洞补上了；
2. 假 worker 改成"名叫 annoeva 的可执行 sleep 脚本"，并在提交信息里写明原因（**dash 对单命令脚本做 exec 优化，会替换掉解释器，destroying argv identity**）——这是真正的踩坑记录，比测试本身更有价值；
3. `test_autoconf_run_refuses_while_worksh_executing` 断言了 `glob(autoconf_*.e) == []`，"不占历史槽位"这个不变量被写死，正是方法论里"防御逻辑必须定义 N 连发行为"的第一次落地。

**四个缺口**（对应本文 3 条应处理项）：
- **E2 的哨兵值**：现有用例 `assert args[2] == "0"` 把这个危险约定**固化成了契约**，必须反向修改，并补一条"空 pid 下钩子安全退出"的用例；
- **E4**：`crontab` 缺失（`FileNotFoundError`）无用例；
- **E3**：拒绝路径的 `notify_error` 正文无用例（现在只测了"日志没被覆盖"）；
- **E1**：建议加一条极便宜的版本一致性用例：`importlib.metadata.version('annoeva')` / `annoeva.__version__` / `pyproject.toml` 三者相等（安装态下跳过）——这类错误只会在发版时暴露，而发版时的代价最大。

---

## 5. 剩余未修清单（合并前四轮，便于一次收口）

| 来源 | 项 | 状态 |
|---|---|---|
| C12/C13 | 进程表索引、两阶段宽限 | 缓行——**现在有 D8 的数据了**，建议下个周期用 `stat` 的 `seconds/projects` 决定是否做（50 项目 / 3000 进程以内大概率不必做） |
| C14 | claim 与 pid 写入非原子 | 缓行，同意 |
| — | `crontab -` 在 BSD/BusyBox 不通用 | 未修；写临时文件再 `crontab <tmp>` 更稳（一行改动） |
| — | `_execute_run` 退出码恒为 0 | 未修；外部调度器集成时会被误读为成功 |
| E2/E3/E4 | 哨兵 0、拒绝告警正文、crontab 缺失 | 本文新增 |
| E5–E10 | 见上 | 本文新增 |

---

## 6. 一句话总结

**代码可以发 2.2.0，但先把版本号真的 bump 上去（E1），并把钩子的 `pid=0` 换成空串（E2）。** 前者是此刻唯一会让发布流程失败的问题，后者是唯一有"杀错东西"潜质的问题；其余八条都是低成本收口，可以并进同一个 patch。

这一轮值得记一笔的是：**评审建议被实施时，实施者两次比评审者想得更远**（D5 的 shebang 形状、D4 的"零副作用"断言）。这比"全盘采纳"更有价值——它说明裁定环节真的在做独立判断，而不是抄药方。
