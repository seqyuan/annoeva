# annoeva 代码审查 v2.1.0（Batch 5 落地复验 + 新问题）

- 日期：2026-12-09
- 基线：`5ef9c8d`（Release v2.1.0），实质变更在 `3cdbca0`（Batch 5，对 `code-review-v1.4.0.md` 的裁定实施）
- 前序：`code-review-v1.4.0.md`（C1–C26）→ `code-review-v1.4.0-response.md`（采纳 18 / 驳回 2.5 / 缓行）
- 本文编号 **D1–D13**，不覆盖 C 系列；§1 先复盘我上一轮的错误，§2 逐条复验落地质量，§3 起是新发现
- 测试基线：**123 passed**（新增 `tests/test_batch5.py` 16 项）

---

## 0. 结论

**采纳的 18 项，工程质量整体过关**：C1 的原子替换是本轮最有价值的一改（顺带把"手动 `sh autoconf.sh` 覆盖正在执行的 work.sh"这条历史路径也真正闭合了——执行中的 `sh` 持有旧 inode），C8 的 load→merge→replace、C2 的错峰、C4 的 seek 尾读、C16 的 bash 统一都是干净的一次性正确修复，没有留下"改一半"的痕迹。

但本轮引入了 **2 个新的中等偏上问题**（D1 告警去重吞掉合法失败、D2 crontab 读失败仍会毁用户表），以及 1 个**把旧问题搬了个位置**的（D6：钩子从"拿裸 pid"变成"该调不调"）。另外 C7 只修了写侧、C3 只修了崩溃侧，两处都需要再补半步。

| 级别 | 条目 |
|---|---|
| 新问题 · 中高 | D1 24h 去重吞掉 rerun 后的真实失败；且先记状态后发送 → 发送失败即丢告警 |
| 新问题 · 中高 | D2 `crontab -l` 失败仍被当成"空表"，写侧成功即抹掉用户全部其他任务 |
| 新问题 · 中 | D3 停摆阈值 900s < 扫描周期 1080s → 任何一次抢锁都必然误报"停摆" |
| 新问题 · 中 | D6 C5 的实现把"钩子拿裸 pid"改成"没有本地进程就不调钩子"，SGE 残留作业失去清理入口 |
| 新问题 · 中 | D4 autoconf 日志轮转在"work.sh 正在执行"判定之前，拒绝重试会挤掉真正的根因日志 |
| 新问题 · 低 | D5 执行者形状仍以"某个 token"为准，docstring 声称的"仅提及 token 不匹配"不成立 |
| 新问题 · 低 | D7–D13（getsize 竞态、心跳数据未展示、NFS 警告在 cron 侧消失、crontab 重复行、stale sign、相对 ANNOEVA_HOME、误导性 IntegrityError） |
| 上轮遗账 | C12/C13/C14 缓行（同意）、C3 重试上限（同意驳回，但需要一个便宜的可见性补丁） |

---

## 1. 先认账：我上一轮说错的地方

### 1.1 C3"首次失败静默"——**事实错误，撤回**

我的原话是"`--retry` 抑制首次告警，导致第一次失败静默"。复验代码路径：

```
autoconf_launch: self.autoconf == 'N'  →  retry_flags = []          # 首次不带 --retry
worker: autoconf_worker(retry=False) → autoconf_run(retry=False)
        _finalize_autoconf: if value == 'err' and not retry: notify_error(...)   # 首次必发
```

`--retry` 只在**先前态已是 `err`** 时传递，即"上一轮已经通知过"。**首次失败恒通知，我的判断错了。** 我提的修法 3（"首次 err 无论 retry 与否都发")确实会把重试重新变成告警风暴——这一条驳回完全正确。

### 1.2 C3"重试上限 3 次"——**药方不该由我下**

我给了诊断（无限重试 + 无上限）和一个自认为便宜的处方（`autoconf_tries`），但没意识到它和既定工作流冲突：**覆盖正确的 info.xlsx 后靠 err 重试自愈、值班零操作**是 v1.3.0 阶段明确裁定的行为。上限 3 会让"坏表 54 分钟烧完额度、新表几小时后才到"变成必须人工 rerun。这个反对成立。

### 1.3 C18 的 mtime 二次确认——**过度设计，撤回**

只保留 `size > 0` 是对的：>0 字节的半截文件在 err 可重试语义下 1–2 周期自愈，加 `info_seen_ts` 列换一个罕见场景的确定性，性价比不成立。

**但请保留一个便宜的可见性补丁**（见 D14）：既然选择无限重试，就必须让"已经重试 N 次"这件事在 `annoeva stat` 里看得见，否则一个永久失败的 autoconf 会以 18 分钟一次、零告警的节奏跑到天荒地老。

---

## 2. 采纳项的落地复验

| 条目 | 落地 | 复验结论 |
|---|---|---|
| C1 原子写 + 生成互斥 | `_utils.py:39-64/92-108`、`project.py:213-219` | ✅ **正确且超预期**：`os.replace` 让"执行中的 sh 持旧 inode"天然安全，手动 `sh autoconf.sh` 这条最危险的路径也一并闭合；清理逻辑移到 replace 之后、跳过 `.tmp.` 也对 |
| C2 清理错峰 | `conf.py:104` | ✅ `7 3 1 * *`，与 `*/18` 不再相交 |
| C4 日志尾读 | `notify.py:54-70` | ✅ seek 尾 16KB；首行可能是半行片段，可接受 |
| C5 钩子只拿已验证 pid | `database.py:230-233`、`update_db.py:347-350` | ⚠️ 方向对，但**矫枉过正 → D6** |
| C6 执行者形状 | `_utils.py:233-297` | ⚠️ 形状判定成立（vim/tail/grep 本体已排除），但**锚点选错 → D5** |
| C7 crontab 写入 | `conf.py:138-154` | ⚠️ **只修了写侧 → D2** |
| C8 配置合并 | `conf.py:53-84` | ✅ 测试覆盖到位；副作用是注释丢失（可接受，建议文档注明） |
| C9 删除 query_record | — | ✅ 删干净 |
| C10 cronnode | `update_db.py:178-191`、`conf.py:96-104` | ✅ 归一 + dedup 告警 + env 前缀；⚠️ 相对路径未归一 → D12 |
| C11 心跳/死人开关 | `update_db.py:35-40/130-163/563-575` | ⚠️ 心跳写对了，**阈值算错 → D3**，**采到的数据没展示 → D8** |
| C15 三态 kill | `_utils.py:352-372/423` | ✅ 调用方语义正确（`NOT_RUNNING` 放行）；`_kill_verified` SIGKILL 后仍无条件返回 KILLED（旧问题，留着无妨） |
| C16 bash 统一 | `update_db.py:483`、`project.py:250` | ✅ 与生成头一致 |
| C17 写侧编码 | `_utils.py:43/92` | ✅ |
| C18 size>0 | `project.py:128-129` | ⚠️ `getsize` 与 `isfile` 之间有竞态 → D7 |
| C19 UNIQUE 索引 | `database.py:100-108` | ⚠️ 兜底成立；但会改写出误导性的错误提示 → D13 |
| C20 杀 autoconf worker | `database.py:236-240`、`update_db.py:352-356` | ✅ 有测试（`test_rerun_kills_live_autoconf_worker`） |
| C21 非 TTY 静音 | `project.py:111-114`、`paths.py:44-50` | ⚠️ NFS 警告在 cron 侧彻底消失 → D9 |
| C22 stat 详情 | `update_db.py:607-620` | ✅ 有 autoconf/conf_pid/日志尾；⚠️ `conf_stde` 可能指向已轮转走的老文件 → D4 |
| C23 ALTER 兜底 | `database.py:96-100` | ✅ |
| C24 删 run_num 分支 | `project.py:266` | ✅ 但 `run_num` 仍被 rerun 写 0/2 并在 stat 中展示（无意义值，见 D14） |
| C25 死数据 | `.gitignore`、`pyproject.toml`、删 `alldb_init.py` | ✅ |
| `from_series` NaN 规整 | `project.py:74-85` | ✅（`autoconf`/`pstat` 未规整，NULL 行的行为等同 'N'，可接受） |
| C3 崩溃循环去重 | `notify.py:106-136/166` | ❌ **引入了更严重的问题 → D1** |

**总体判断**：18 项里 12 项干净通过，5 项需要补半步，1 项（C3 去重）引入了回归。没有出现"修了 A 弄坏 B"的结构性问题，原子写与三态 kill 的抽象方向都是对的。

**裁定：v2.1.0 可以保持已发布状态，但 D1/D2 必须在下一个 patch（2.1.1）止血**，理由见 §6.4：这两条都属于"只在坏日子里发作、发作时把运维赖以发现问题的手段自己关掉"的类型——D1 关掉告警通道，D2 关掉系统本身的调度。它们不影响正常流水线的正确性，因此不必召回；但也不应在生产上多留一个发布周期。

**一条对评审方法本身的观察**：本轮三个中高风险（D1 去重、D3 阈值、D6 钩子守卫）有一个共同形态——**它们都是"防御机制自身的边界条件没推到底"**：去重没定义"什么算新的一次"、阈值没和调度周期对齐、守卫没定义"没有对象可守卫时怎么办"。建议把这条固定成后续评审的一栏：*每条新增的防御/降噪/守卫逻辑，必须写明它在"什么都不存在"和"连续发生 N 次"这两个极端下的行为*。前四轮抓到的都是"功能做错了"，这一轮抓到的全是"防御做过头或做偏了"——后者更隐蔽，因为正常路径完全测不出来。

---

## 3. 新问题

### D1【中高】24h 去重会吞掉"rerun 之后的真实失败"，且发送失败也会消耗配额

**证据** `notify.py:106-136`、`notify.py:166`

```python
def _dedup_allow(key, window_seconds):
    ...
    if now - float(state.get(key, 0)) < window_seconds:
        return False
    state[key] = now            # ← 先记账
    ... 写盘 ...
    return True                 # ← 记账与"发没发出去"无关

def notify_error(...):
    ...
    if not _dedup_allow(f'{proid}:{stage}', ERROR_DEDUP_SECONDS):   # 86400s
        return False
    return notify_text(text)
```

**场景 A（吞掉合法失败）**
09:00 流水线失败 → 告警。值班定位、改脚本、`annoeva rerun -p X`，10:00 再次失败——**这是另一个 bug**，但 `(P1, work)` 的 key 仍在 24h 窗口内 → **一条都不发**，项目静默躺在 `err`，直到次日 09:00 之后才可能再响。

流水线的真实节奏就是"失败→修→再失败→再修"。24h 的粗粒度 key 把"同一次失败的崩溃循环"和"两次独立的失败"当成了一回事。而 `rerun` 是最强的"这是新一次尝试"的信号，却没有清掉 key。

**场景 B（丢告警）**
10:00 失败的告警在 `state[key]=now` 之后、`urlopen` 之前；webhook 超时/5xx/URL 写错 → `notify_text` 返回 False，但配额已被消耗 → 18 分钟后的重试、以及之后 24 小时内的一切同 stage 失败全部静默。同文件里的 `_maybe_alert_stall` 恰恰是**反着写**的（`if sent: 才写 ALERT_STATE_PATH`），两处不一致。

**还叠加一层**：`notify_error` 在 dedup 判定**之前**就构造了 text，`_read_log_tail` 每次都读 16KB；去重命中时这份 IO 纯属浪费（小问题，顺手改）。

**修法（三处，都很小）**
1. **先发后记**：`notify_text` 成功返回 True 才写 dedup 状态；无 webhook/发送失败不消耗配额。
2. **状态跃迁即清 key**：`rerun()` 里清 `f'{proid}:work'` 与 `f'{proid}:autoconf'`；`_execute_run` 判定 `done`、`_finalize_autoconf` 判定 `Y` 时同样清。语义变成"**同一个 err 状态** 24h 一条"，正好是要防的崩溃循环。
3. 把 dedup 判定提到 text 构造之前。

**验收**
- 单测：err → rerun → err（间隔 1 分钟）→ 发送 2 次。
- 单测：`urlopen` 抛异常 → 第二次调用仍会尝试发送（配额未被消耗）。
- 单测：成功（`done`）后再次 err → 立即发送。

---

### D2【中高】`crontab -l` 失败仍被当成"空表"，写侧成功即抹掉用户全部其他任务

**证据** `conf.py:91-93` + `conf.py:148-154`

```python
p = subprocess.Popen('crontab -l', shell=True, stdout=PIPE, stderr=PIPE)
stdoutput, erroutput = p.communicate()
crontable = str(stdoutput, 'utf-8').split('\n')     # ← returncode 从未检查
```

C7 修好了**写**（`subprocess.run` + 返回码 + 备份），但**读**这一半没修：

`crontab -l` 返回非 0 有两种含义——(a) 用户没有 crontab（正常，stderr 形如 `no crontab for user`）；(b) 读失败（NIS/LDAP 后端暂时不可用、`/var/spool/cron` 权限异常、PAM 抖动）。当前代码把两者都当成"空表"：`found1 = found2 = False` → 追加两行 → `crontab -` 写入成功。**用户的其他定时任务在这次操作中全部消失，而命令打印成功。** 更糟的是备份文件里写的是 `stdoutput`，也就是空串——**备份不可恢复**。

`crontab -l` 的失败率当然远低于写，但这一条和 C7 本来就在同一段代码里，代价是 3 行。

**修法**
```python
if p.returncode != 0 and b'no crontab' not in erroutput.lower():
    sys.stderr.write(f"读取现有 crontab 失败，已中止（未做任何修改）: {erroutput[:200]!r}\n")
    return
```
（部分地区/发行版的文案不同，判断条件可用 `not stdoutput` + stderr 非空兜底；关键是**别把读失败当成空表**。）

**验收**
- 单测：mock `crontab -l` 返回码 1 且 stderr 不含 `no crontab` → `add_cron` 不调用 `crontab -`，且打印中止信息。

---

### D3【中】停摆阈值 900s < 扫描周期 1080s → 任何一次抢锁都必然误报"停摆"

**证据** `update_db.py:29` `STALL_THRESHOLD_SECONDS = 900`，`conf.py:103` `*/18`

Batch 5 让每轮扫描在**结束时**写 `pass_end` 心跳（`update_db.py:151`）。于是：

- 上一轮在 T 结束 → 心跳 `ts = T`；
- 下一轮在 `T + 18min` 触发，若锁被别人占着（**重复的 crontab 行**、值班手动 `annoeva cron -m 1`、mode 2 正在跑）→ `_maybe_alert_stall` 读到 `age ≈ 1080s > 900s` → **发"cron 扫描疑似挂死"**。

也就是说：**健康的系统只要发生一次锁争用，就必然误报停摆**。阈值必须大于扫描周期才有区分度。修 C11 之前，这个误报可能被"心跳恰好在项目循环中途"掩盖；现在 `pass_end` 让它变得确定性触发。

**修法**：阈值取 `2 × 周期`（如 2160s），或者更稳的做法——在拿不到锁时**记下当时的心跳 ts，N 秒后复查**：只有"ts 完全没动"才判挂死（真挂死的进程不会再写心跳，健康进程几秒内就会推进 phase）。

**验收**
- 单测：心跳 `ts = now - 1080`，模拟抢锁失败 → 不发告警；`ts = now - 2h` → 发一次。

---

### D4【中】日志轮转先于"work.sh 正在执行"判定，拒绝重试会挤掉真正的根因日志

**证据** `project.py:207`（轮转）先于 `project.py:213-219`（running 判定）

```python
self._rotate_autoconf_logs(...)              # 把上一轮的 autoconf.sh.e → autoconf_<ts>.e
if self._find_running_worksh_pid(worksh):    # 然后才发现 work.sh 在跑
    ... 写 "work.sh 正在执行..." 到 autoconf.sh.e
    self._finalize_autoconf(sqldb, 'err', ...)
```

在无限重试语义下这是**每 18 分钟一次**的路径：流水线跑 3 小时 → 10 次拒绝重试 → 10 份 "work.sh 正在执行" 的日志进入 10 个历史槽位 → **最初那次真正的失败日志被挤出去**（`AUTOCONF_LOG_HISTORY = 10`），值班回头排查只剩一堆"正在执行"。

另外 `_rotate_autoconf_logs` 用**秒级时间戳**命名，同一秒内的两次尝试会互相覆盖（`os.replace`）；实战里很少，但和上面的槽位浪费是同一个根因：**轮转不该发生在一个"什么都没做"的尝试上**。

**修法**：把 running 判定提到 `_rotate_autoconf_logs` **之前**（此时 `.e` 还是上一轮的，正是不该动的那份）；或者拒绝路径不写 `autoconf.sh.e`，只写 `conf_stde` 字段。附带收益：`conf_stde` 指向的文件不再被下一次轮转搬走（D14 提到 `stat` 读不到的问题也是同一个根因）。

**验收**
- 构造一次真实失败 + 3 次"work.sh 正在执行"的拒绝 → 历史里仍能找到那条真实失败的 `.e`。

---

### D5【低】"执行者形状"仍以"某个 token"为准，docstring 的承诺不成立

**证据** `_utils.py:233-244`

```python
def _is_annoeva_entry(cmdline) -> bool:
    for arg in cmdline:                       # ← 任意位置
        if arg and (arg == 'annoeva.scripts.eva' or os.path.basename(arg) == 'annoeva'):
            return True
```

实测（本轮复验脚本）：

```
cmdline_matches_worksh(['grep','annoeva','run','-w',W], W)                → True
cmdline_matches_worksh(['python','-c','import x','annoeva','run','-w',W], W) → True
cmdline_matches_autoconf(['grep','autoconf','annoeva.scripts.eva','-p','P1'],'P1') → True
```

docstring 写的是"arbitrary processes merely mentioning these tokens do not match"，**不成立**。反之还有一类假阴性：

```
cmdline_matches_worksh(['bash','-c','annoeva run -p P1 -w '+W], W) → False
```

（`bash -c` 的整条命令是**一个** token，不拆词。）当前 cron 侧都是用 argv 列表直接 Popen，所以两类都不会真的触发；但这条判定的**全部价值**就是"别人起了一个名字相似的进程"，而它现在给出的保证比声称的弱。

**修法（锚定 argv[0]，10 行）**
```python
def _annoeva_subcmd(cmdline):
    if not cmdline: return None
    head = os.path.basename(cmdline[0])
    if head == 'annoeva' and len(cmdline) > 1:
        return cmdline[1]
    if len(cmdline) > 3 and head.startswith('python') \
            and cmdline[1] == '-m' and cmdline[2] == 'annoeva.scripts.eva':
        return cmdline[3]
    return None
```
`worksh` 形状 1 用 `_annoeva_subcmd(cmdline) == 'run'`，autoconf 用 `== 'autoconf'`；shell 形状同样把 `cmdline[0]` 限定为 `sh/bash/dash`（已经这么做了）。顺带支持 `python3.11` 这类带版本号的可执行名。

**验收**
- 上表四行 + `['bash', W]`、`['annoeva','run','-w',W]` 的期望值固定成用例。

---

### D6【中】C5 的实现把"钩子拿裸 pid"改成"没有本地进程就不调钩子"

**证据** `database.py:230-233`、`update_db.py:347-350`

```python
verified = resolve_worksh_pid(pid, worksh)
if verified:                                  # ← 找不到本地进程就整段跳过
    run_kill_hook(ptype, proid, workdir, verified)
result = kill_worksh_tree(pid, worksh)
```

C5 的本意是"别拿复用后的 pid 去删别人的作业"，方向对；但实现方式是"**校验不过就完全不调钩子**"。而钩子（`qdel` 包装）恰恰是为 B8 那个场景存在的：

> 节点重启 / wrapper 被 `kill -9` / OOM → 本地没有任何进程了，`work.sh` 提交的 SGE 作业还在跑 → `pstat` 仍是 `run`。

这时 `resolve_worksh_pid` 返回 0 → **钩子不调** → `kill_worksh_tree` 返回 `NOT_RUNNING` → `delete` 顺利删掉行。结果是：**行没了，集群上还在烧机时**——这正是 B8 要消灭的"孤儿作业"，被 C5 的修复重新打开。

**修法**：把钩子的输入从"pid"降级为"提示"，并允许无 pid 调用：
- `pstat == 'run'` 时**无条件**调用钩子：有验证过的 pid 就传 pid，没有就传 `0`（钩子自己按 proid/workdir 找作业，这才是它真正需要的信息）；
- 或者把 `run_kill_hook(ptype, proid, workdir, pid_or_0)` 的语义写进文档，并在钩子失败时打印警告（现在钩子失败也是警告不阻断，语义已经对了）。

**验收**
- 单测：`pstat='run'`、无任何本地进程、配置了 hook → hook 被调用一次，参数 pid 为 `0`。

---

### D7【低】`check_info` 的 `getsize` 与 `isfile` 之间有竞态

`project.py:128-129`：
```python
if os.path.isfile(path) and os.path.getsize(path) > 0:
```
scp 在两次 syscall 之间把文件替换/删除（`rm` + 重传是很常见的操作）→ `FileNotFoundError`。它会被 `update_projects_status` 的 per-project `except Exception` 吞掉并 `continue`，**该项目本轮的其他阶段（data/autoconf/launch/stat）全部跳过**，最长延迟一个周期。属于"修 C18 引入的新异常面"，包一层 `try/except OSError` 即可，`check_data` 同理（虽然它没有 getsize）。

### D8【低】C11 采到的扫描耗时/项目数没有展示

`update_db.py:151-163` 把 `projects` 与 `seconds` 写进了心跳——这是 C12/C13"用数据决定何时做规模化改造"的**唯一数据源**，但 `_warn_stale_scan`（`update_db.py:563-575`）只打印年龄。数据采了不用，等于没采。

**修法**：`stat` 表头固定打一行（不只在超阈值时）：
```
最后扫描: 3 分钟前 | 42 个项目 | 12.3s
```
顺带把 `3 * 18 * 60` 与 `*/18` 抽成同一个常量（现在阈值散落在 `update_db.py:29`、`update_db.py:570`、`conf.py:103` 三处，改周期必然漏改一处）。

### D9【低】`warn_if_network_fs` 在 cron 侧彻底消失

`paths.py:44-50` 加了 `if not sys.stdout.isatty(): return`。C21 的诉求是"别每 18 分钟发一封邮件"，但现在的效果是：**在 cron 里，ANNOEVA_HOME 落在 NFS 上这件事再也不会被任何渠道报告**。而 B5 的核心风险（SQLite WAL + flock 在 NFS 上不可靠/挂死）恰恰只在 cron 侧发作。

**修法**：非 TTY 时不 print，改为 `notify_text_dedup(..., 'nfs_home', 86400)` 或写进心跳字段，由 `stat` 展示。

### D10【低】`add_cron` 可能产出重复行

`conf.py:113-121`：同一张表里若既有 `# annoeva:cron:1` 标记行、又有一条历史遗留的 `annoeva cron -m 1` 行，则**两条分支都会追加 `line1`** → 表里出现两条相同的 `*/18`。cron 每 18 分钟起两个进程，第二个必然抢锁失败 → 触发 `_maybe_alert_stall`（叠加 D3 就是每 18 分钟一条"停摆"告警）。

**修法**：循环结束后对 `newtable` 去重（保留首次出现），或标记 `found1` 后忽略后续 legacy 行。

### D11【低】`_execute_run` 执行前不清理残留 `.sign`

`update_db.py:478-486`：`decorate_shell` 在"已装饰"时**提前返回、不清理 `work.sh.*`**，随后 Popen 前也没有 `rm work.sh.sign`。于是判定条件 `proc.returncode == 0 and os.path.isfile(worksh+'.sign')` 可能读到**上一轮**的 sign。正常路径上 `rerun` 会删掉它，所以当前不构成线上 bug；但 `--force`（跳过 flock、明确允许两个 wrapper 并行）下，先完成的一方写 sign，另一方即使失败也会被判 `done`——把"日志被截断"这个已声明的风险升级成"**失败被记为成功**"。

**修法**：Popen 前 `try: os.remove(worksh+'.sign') except FileNotFoundError: pass`。一行，收益是把 `--force` 的破坏半径限制在文档声明的范围内。

### D12【低】相对路径的 `ANNOEVA_HOME` 会被原样写进 crontab

`conf.py:98-100`：
```python
if os.environ.get('ANNOEVA_HOME'):
    env_prefix = f'env ANNOEVA_HOME={shlex.quote(os.environ["ANNOEVA_HOME"])} '
```
值未归一。交互 shell 里 `export ANNOEVA_HOME=annoeva_data`（相对当前目录）能正常工作；写进 crontab 后 cron 的 cwd 是 `$HOME`，**同一个字符串指向了另一个目录**——又回到 C10 想消灭的"cron 与 shell 用两个库"。

**修法**：`os.path.abspath(os.environ['ANNOEVA_HOME'])`，或相对路径直接拒绝并提示。

### D13【低】UNIQUE 索引把工作目录冲突报成"项目已存在"

`database.py:100-108` 加了 `UNIQUE INDEX(workdir)`；`addproject` 捕获 `IntegrityError` 后统一打印：

> 项目 P1 已存在，如需重跑请用 annoeva rerun -p P1

工作目录冲突（proid 是新的、目录被别人占了）也会命中这条提示，用户会去 rerun 一个不存在的项目。正常顺序下 `insert_tb_sql` 的 realpath 预检会先抛出正确信息，只有并发或路径写法差异（尾斜杠、软链）才会走到索引兜底——概率低但提示误导。

**修法**：`except IntegrityError as e: 'workdir' in str(e) → 打印"目录已被监控"，否则打印"项目已存在"`。

### D14【建议】既然保留无限重试，就让"重试了多少次"看得见

`autoconf='err'` 现在会以 18 分钟一次的节奏永远重试，而首次之后**再无任何告警**（`--retry` 静默 + D1 的 24h 去重）。这在"坏表几小时后被覆盖"的正常剧本里是对的，但"配错了 ptype / autoconf 路径写错"这种**永远不会自愈**的剧本，也会安静地跑到天荒地老，只留下每 18 分钟一次的空转（每次都 `_rotate_autoconf_logs` + 全进程表扫描）。

不需要加 `autoconf_tries` 列，最便宜的版本：**用 `conf_stde` 文件的 mtime 作为"最近一次尝试时间"**，在 `stat` 里展示：

```
autoconf: err (持续 3h27m, 最近尝试 12 分钟前)
```

一行代码的判断（`os.path.getmtime`），零 schema 迁移，把"静默空转"变成"看得见的空转"。

---

## 4. 仍未修 / 建议维持的判断

| 项 | 状态 | 我的意见 |
|---|---|---|
| C12 进程表索引、C13 两阶段宽限 | 缓行（同意） | 但请先落 D8（把 `seconds`/`projects` 打到 `stat` 表头），否则"有数据再决定"永远不会有数据 |
| C14 claim/pid 非原子 | 驳回（同意） | 秒级失败的收尾落空只会晚一个周期收敛，不值得为它改架构 |
| C3 重试上限 | 驳回（同意） | 用 D14 的"可见性"替代"限制"，成本更低且不违背工作流 |
| C26 `get_config_autoconf` 异常面 | 未采纳 | 可以顺手：`yaml.YAMLError` → 写 `autoconf.sh.e` 后判 err；值为 `None` 时直接 err。当前坏 YAML 会让 worker 带 traceback 死掉，日志在 `wrapper.log` 里，比自解释的 stderr 难查 |
| 端口/GNU 依赖 | — | `crontab -` 在 BSD/BusyBox 上不通用（Vixie cron 支持）；写临时文件再 `crontab <tmp>` 更稳，也省掉"stdin 是否是 TTY"的顾虑 |

**代码整洁度（本轮新增）**：`update_db.py:18` 的 `import psutil` 已无用（`pid_exists` 调用被 C15 删掉了）；`notify.py:22` 的 `from pathlib import Path` 无用；`conf.py` 里 `import subprocess` 出现两次（第 4 行与第 6 行）；`stat` 详情里 `run_num` 现在恒为 0/2，打印出来只会误导。

---

## 5. 测试评价

`tests/test_batch5.py` 16 项，覆盖面比预期好：原子替换、拒绝重生成、大文件日志尾、配置保留、crontab 失败提示、cronnode 短名、空库心跳、stat 告警、pid 复用放行、0 字节 info、杀 autoconf worker、stat 详情——基本是"每条修复一个用例"。

**三个缺口，正好是本文三条中高风险的落点**：
1. **告警去重的语义边界**（D1）：现有 `test_notify_error_dedup_24h` 只断言"第二次不发"，没断言"rerun 之后应该发"、"发送失败不应消耗配额"。这两条恰恰是去重会不会变成"静默器"的分界线。
2. **`crontab -l` 失败**（D2）：`test_crontab_failure_reports_backup` 只覆盖写侧。读侧失败一个用例都没。
3. **停摆阈值与周期的关系**（D3）：`test_stat_warns_on_stale_heartbeat` 用的是远超阈值的年龄；缺一个"心跳恰好一个周期旧 + 抢锁失败 → 不应告警"的边界用例。

另建议补：D4 的"拒绝重试不得挤掉真实失败日志"、D6 的"无本地进程也要调 hook"、D5 的四条 cmdline 期望值固定。

---

## 6. 审核意见：建议怎么修、先修哪个、哪些不要做

### 6.1 优先级与批次

| 条目 | 级别 | 改动量 | 建议版本 | 一句话理由 |
|---|---|---|---|---|
| D1 告警去重语义 | 中高 | ~30 行 | **2.1.1** | 唯一一条会"把告警通道自己关掉"的回归 |
| D2 `crontab -l` 读失败 | 中高 | 5 行 | **2.1.1** | 唯一一条能毁用户全局配置的路径，且备份也不可用 |
| D3 停摆阈值 | 中 | 3 行 + 常量 | **2.1.1** | 健康系统自报故障，会训练值班忽略告警 |
| D6 钩子跳过 | 中 | ~10 行 | **2.1.1** | 孤儿作业重新出现，正是 B8 的攻击面 |
| D4 轮转顺序 | 中 | ~15 行 | **2.1.1** | 排障时根因日志被"正在执行"挤掉 |
| D7 `getsize` 竞态 | 低 | 3 行 | 2.1.1 | 顺手，避免整项目跳过一轮 |
| D10 crontab 重复行 | 低 | 5 行 | 2.1.1 | 与 D3 叠加会变成每 18 分钟误报 |
| D11 残留 `.sign` | 低 | 1 行 | 2.1.1 | 把 `--force` 的破坏半径收回文档声明范围 |
| D5 argv 锚点 | 低 | ~20 行 | 2.2.0 | 当前不触发，但承诺与实现不符 |
| D8 心跳数据展示 | 低 | ~10 行 | 2.2.0 | C12/C13 缓行的先决条件（没有数据就永远不该做） |
| D9 NFS 警告通道 | 低 | ~10 行 | 2.2.0 | B5 的风险只在 cron 侧发作，而 cron 侧现在听不见 |
| D12 相对 ANNOEVA_HOME | 低 | 2 行 | 2.2.0 | 又回到"两个库"的老坑 |
| D13 误导性提示 | 低 | 3 行 | 2.2.0 | 低概率但会把用户引向错误动作 |
| D14 err 可见性 | 建议 | ~10 行 | 2.2.0 | 替代被驳回的"重试上限"，成本低且不违背工作流 |
| C26 配置异常面 | 低 | ~15 行 | 2.2.0 | 坏 YAML 只剩 wrapper.log 里的 traceback |
| 整洁度 | 低 | — | 随手 | 无用 import ×3、重复 import ×2、`run_num` 展示 |

2.1.1 = 只做前 8 条 + 对应测试；2.2.0 = 其余 + D14。不建议为了凑整把两批合并——前 8 条彼此独立、每条都能单独回滚。

### 6.2 三条止血补丁草案

**D1（`notify.py`）**
```python
# 1) 先发后记：删掉 _dedup_allow 里的 state[key]=now + 写盘，改为显式两步

def _dedup_hit(key, window):        # 只读，不改状态
    ...
    return now - float(state.get(key, 0)) < window

def _dedup_record(key):             # 只在发送成功后调用
    state = _load_state(); state[key] = time.time(); _save_state(state)

def notify_error(proid, ptype, workdir, stage, log_path):
    key = f'{proid}:{stage}'
    if _dedup_hit(key, ERROR_DEDUP_SECONDS):
        return False
    text = ...                      # 判定之后再构造，省掉去重命中的 16KB 读
    if notify_text(text):
        _dedup_record(key)
        return True
    return False

# 2) 状态跃迁即清 key（三处调用）
#    rerun()                      -> _dedup_clear(f'{proid}:work'); _dedup_clear(f'{proid}:autoconf')
#    _execute_run() pstat=='done' -> _dedup_clear(f'{proid}:work')
#    _finalize_autoconf() 'Y'     -> _dedup_clear(f'{proid}:autoconf')
# 语义从 "同一 key 24h 一条" 变成 "同一个 err 状态 24h 一条"。
```

**D2（`conf.py:91`）**
```python
p = subprocess.Popen('crontab -l', shell=True, stdout=PIPE, stderr=PIPE)
stdoutput, erroutput = p.communicate()
if p.returncode != 0 and b'no crontab' not in erroutput.lower():
    sys.stderr.write(f"读取现有 crontab 失败，已中止且未做任何修改: "
                     f"{erroutput.decode(errors='replace')[:200]}\n")
    return
```

**D3（`update_db.py` + `conf.py`）**
```python
# 单一常量来源，三方共用
SCAN_INTERVAL_SECONDS = 18 * 60                     # paths.py 或一个 constants 段
STALL_THRESHOLD_SECONDS = 2 * SCAN_INTERVAL_SECONDS # 900 -> 2160
# _warn_stale_scan 的 3 * 18 * 60 改成 3 * SCAN_INTERVAL_SECONDS
# conf.py 的 '*/18' 由同一常量拼出，避免改周期漏改阈值
```
（更稳的版本：抢锁失败时记下当时 `ts`，N 秒后复查，只有 `ts` 完全没动才判挂死。D3 的价值不止于消噪——现在这个阈值会把"真挂死"和"刚好在跑"混在一起，等于停摆告警本身也没有可信度。）

### 6.3 明确不建议做的事

1. **不要为了"响"而取消去重**。去掉 24h 窗口，worker 崩溃循环立刻回到每 18 分钟一条。D1 的修法是"把"新的一次"定义清楚"，不是拆掉降噪。
2. **不要把窗口缩短到 5–10 分钟来绕开 D1**。治标：真实失败往往在 rerun 后 1 分钟内发生，缩短窗口仍会吞掉它，同时失去降噪意义。
3. **不要现在做 C12/C13（进程表索引、两阶段宽限）**。我上一轮也把它们放在最后——先有 D8 的 `seconds`/`projects` 数据，再决定是否值得改签名。为了想象中的规模改三处方法签名，违背你们"保持简洁"的硬约束。
4. **不要加 `autoconf_tries` 列**。D14 用 `conf_stde` 的 mtime 就能表达"最近一次尝试"与"err 持续多久"，零 schema 迁移——这条我上一轮提得不好，这次收回。
5. **不要用 `shell=True` 执行用户/配置提供的任何东西**（`crontab -l` 是唯一残留的 `shell=True`，顺手改成 `['crontab','-l']`；`get_annoeva_cron_cmd` 已经用 shlex 处理得很好）。

### 6.4 发版判定

- **2.1.1（止血，建议一个 PR）**：D1、D2、D3、D6、D4、D7、D10、D11 + §5 列的三条测试。八条互相独立，单条改动量都在 30 行以内，可逐条 review。
- **2.2.0（可见性与整洁）**：D5、D8、D9、D12、D13、D14、C26 + 整洁度。
- **不建议召回 2.1.0**：D1/D2 都不影响正常流水线的正确性，只在"失败"与"配置变更"这两个非常规路径上放大伤害；召回成本远大于多留一个周期的风险。

### 6.5 验收口径（一句话版）

| 条目 | 一句话验收 |
|---|---|
| D1 | `rerun` 后的失败必响；webhook 发送失败不消耗配额；`done`/`Y` 之后再次 err 立即响 |
| D2 | 读 crontab 失败时零修改并报错；备份内容非空 |
| D3 | 一夜无锁争用告警；人为持锁 2h 必报且只报一次 |
| D6 | `pstat='run'`、无本地进程、配置了 hook → hook 被调用（pid=0） |
| D4 | 真实失败 + 3 次拒绝重试后，历史里仍能找到那条真实失败的 `.e` |
| D5 | 六条 cmdline 期望值固定成表驱动用例 |
| D8 | `stat` 表头恒显"最后扫描 / 项目数 / 耗时" |
| D14 | `stat` 对 err 项目显示"持续时长 + 最近尝试" |

---

## 附：本轮实证

```
# D5：形状判定仍以"任意 token"为准
cmdline_matches_worksh(['grep','annoeva','run','-w',W], W)                    → True
cmdline_matches_worksh(['python','-c','import x','annoeva','run','-w',W], W)  → True
cmdline_matches_autoconf(['grep','autoconf','annoeva.scripts.eva','-p','P1'],'P1') → True
cmdline_matches_worksh(['bash','-c','annoeva run -p P1 -w '+W], W)            → False

# 正确行为（对照）
['/usr/bin/python3','-m','annoeva.scripts.eva','run','-p','P1','-w',W]        → True
['bash',W] / ['/bin/sh',W] / ['vim',W] / ['tail','-f',W]                      → True/True/False/False
```

```
# D3：阈值与周期
STALL_THRESHOLD_SECONDS = 900          (update_db.py:29)
cron 周期                  = 1080 s     (conf.py:103  */18)
→ 900 < 1080，pass_end 心跳在下一拍必然是 1080s 旧

# D2：读失败未被区分
conf.py:91  p = Popen('crontab -l' ...); stdoutput, erroutput = communicate()
conf.py:93  crontable = str(stdoutput,'utf-8').split('\n')   # p.returncode 从未被读
```
