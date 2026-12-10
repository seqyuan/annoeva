# annoeva 代码审查 v2.2.5（2.2.5 修复批次复验）

- 日期：2026-12-10
- 基线：`228633b`（Release `511dbfa`，v2.2.5）
- 前序：`code-review-v2.2.4.md`（F1–F9）
- 本文编号 **G1–G5**，只覆盖 F 系列的落地复验与本轮新发现
- 测试基线：**210 passed**（`test_225.py` 14 项新增），`pyflakes annoeva` 与 2.2.4 同水平（仅 `__init__.py` 的 re-export 误报）

---

## 0. 结论

**F 系列 7 条全部落地，实施质量高于我的药方；但 F6 的重构把一个既有语义改坏了——`etime` 现在记录的是开始时间。**

| 级别 | 条目 |
|---|---|
| **中低（本轮引入的回归）** | **G1** `_execute_run` 把 `now` 从 `communicate()` 之后挪到了 Popen 之前 → `etime` = 运行开始时刻（长流程等于 `stime`） |
| 低 | **G2** F3 的提示语在非手动场景（`--force` 重叠）也会说"本次为手动执行" |
| 低 | **G3** `rerun` 未清 `{proid}:launch` 去重键，与 D1 已确立的"rerun = 新一集"语义不一致（1 行） |
| 低·流程 | **G4** `code-review-v2.2.4.md` §5 仍把 F5 列为"待裁定"，实际已采纳；F8/F9 未做也未记录裁定 |
| 说明·决策项 | **G5** F1 告警在共享根因（整盘只读/NFS 掉线）下是 N 条/小时，不是 1 条 |

**G1 必须修**（一行位置），G2–G4 同批顺手，G5 只需你确认取舍。

---

## 1. 逐条复验

| 条目 | 落地 | 结论 |
|---|---|---|
| **F6** sign 删不掉 → 不执行 | `update_db.py:534-573` | ✅ **比我的药方正确**：我写的是"不跑，按 err 收尾"，但没写清为什么不能用 `return`——实施者在注释里补全了推理：bare `return` 会留下 `pstat='run'` + 残留 sign，`check_work_stat` 仍会判 `done`，等于绕一圈回到假成功。落库路径改为"写入 `.e` 说明原因 → 走受守卫的 err 收尾"，`.e` 正是 `notify_error` 引用的文件 ✅ |
| **F6** `rerun` 收口 | `update_db.py:384-390` | ✅ `OSError` 全部吞掉并注释了"为什么安全"：wrapper 会再删一次，删不掉就拒绝执行。两道防线语义闭合 |
| **F2** 受守卫的收尾 | `project.py:476-491` | ✅ `_finalize_pstat` + rowcount，与 `check_autoconf_stat._finalize` 完全同构；`dedup_clear` 也改成条件执行 |
| **F2** 三处调用点 | `project.py:546-568` | ✅ 早返回分支与终态分支都换成了 `_finalize_pstat`；`self.pstat` 只在 rowcount==1 时更新，内存态与库态不再可能分叉 |
| **F2** 两处启动回退 | `project.py:188-196`、`:441-449` | ✅ **超出我的药方**：我写的是无条件回退，实施者改成 `WHERE ... = 'running'` / `= 'run'`，把"回退"也纳入认领归属——并发 rerun 重置后，失败的启动方不会再把 `-` 抢回去 |
| **F1** 启动失败告警 | `project.py:196-205`、`:449-459` | ✅ `notify_text_dedup('{proid}:launch', 3600)`，两处共用同一 key（同一项目只响一条）；注释写明了"否则 stat 与待启动逐字同形" |
| **F4** `busy_timeout` | `database.py:40-43` | ✅ 赋值在 `connect()` 之后、`crt_tb_sql()` 之前，schema 初始化本身也受保护 |
| **F5** `errors` 计数 | `update_db.py:132`、`:151` | ✅ 计数在 per-project 兜底里递增；`pass_end` 每次重建心跳，不会残留上一轮的 `errors` |
| **F5** `stat` 红字 | `update_db.py:655-660` | ✅ 只在 `errors` 真值时追加，健康轮次输出与之前逐字相同（测试也钉住了这点） |
| **F7** 截断提示 | `update_db.py:741-749` | ✅ 用 `before - after` 真算被隐藏的行数，不是写死；`hidden == 0` 时不打印 |
| **F3** 契约 | `README.md:94/104-105`、`README.rst:115-118` | ✅ 两份 README 同步改；`&& next-step` 的错误示例就地说明为什么不能依赖 |
| **F3** 未 finalize 提示 | `update_db.py:590-594` | ✅ 位置正确（在 rowcount 判定之后）——见 G2 的措辞 |

---

## 2. 新发现

### G1【中低】`etime` 记成了运行**开始**时间（本轮引入的回归）

**证据** `update_db.py:548` 与 `:583-587`：

```python
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')   # ← 548：Popen 之前
    pstat = 'err'
    if sign_error is None:
        ...
        proc = subprocess.Popen(['/bin/bash', worksh], ...)
        proc.communicate()                                # ← 阻塞整个流程时长
        time.sleep(3)
    ...
        "UPDATE projects SET pstat = ?, etime = ? ...", (pstat, now, projectid, os.getpid())
```

2.2.4 里这一行在 `communicate()` **之后**（`git show 38ba015:annoeva/db/update_db.py` 可对）。F6 重构把执行体塞进 `if sign_error is None:` 时，`now` 被一起前移了。

**实证**（附录 A-1，一个 8s 的假 pipeline）：

```
verdict=done  pipeline 11s  真实结束=11:28:40  入库 etime=2026-12-10 11:28:29
etime 早于真实结束: 11 秒
```

**后果**（按字段的实际用途排）：
1. `stat` 的 `etime` 列对长流程等于 `stime`——"这个项目什么时候跑完的"彻底失真，而这是值班判断"昨晚那批跑完了没"的唯一依据；
2. `database.py:68` 的字段定义就是 `work.sh execute end time`，现在不成立；
3. `cleanup_old_projects`（`update_db.py:205-215`）的 30 天边界按 `etime` 算，会随流程时长前移——无害，但这是第二个受影响的读取方；
4. 12 小时的流程 → `etime` 早 12 小时；跑跨天的项目会看起来"早就结束了"。

**修法**（移动一行，不动 F6 的结构）：

```python
    pstat = 'err'

    if sign_error is None:
        ...  # 原样
    else:
        ...  # 原样

    if pstat == 'err':
        print(f'{worksh}.e')

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')   # ← 移到这里
    tbj = SQLiteDB(dbpath=DB_PATH)
```

**验收**（一条就能钉住，且与现有测试风格一致）：

```python
def test_g1_etime_is_the_end_not_the_start(monkeypatch, tmp_path, no_sleep):
    # 假 pipeline 里 `sleep 2`（shell 的真 sleep，no_sleep 只影响 Python）
    # 断言 etime >= 脚本开始后 1s，即"结束时间"而不是"开始时间"
```

> 顺带：`_execute_run` 里 `import time` 在函数体内且与模块级 import 重复，F6 重构后仍然如此——不影响正确性，可以顺手删。

---

### G2【低·措辞】"本次为手动执行"会在非手动场景打印

`update_db.py:590-594` 的 `not finalized` 有三个来源，提示语只覆盖了第一种：

| 来源 | 提示是否正确 |
|---|---|
| 手动 `annoeva run`（pstat='err'/'-'，或 pid 不是自己） | ✅ 正确 |
| `--force` 重叠：另一个 wrapper 已完成并收尾，本次 pid 不匹配 | ❌ 本次是 cron/wrapper 执行，不是手动 |
| 极端竞态：`check_work_stat` 把 pid 改写成另一个并发执行的 pid | ❌ 同上 |

建议改成与成因无关的表述，例如：

```
本次执行结果未写入项目状态（项目状态已变更、行已删除，或本次为手动执行）；
如需正式重跑请 annoeva rerun -p X
```

代价：一行文案。收益：不把值班引向"我明明是 cron 跑的，为什么说手动"。

---

### G3【低·1 行】`rerun` 未清 `{proid}:launch`

D1 确立的语义是"rerun 是最强的『新一次尝试』信号，清掉该项目的告警配额"，`rerun` 现在清了 `:work` 与 `:autoconf`（`update_db.py:430-431`），但没有 `:launch`。

后果：`Analysis/` 修好后重新 rerun，若因为**另一个**原因（比如新的 Popen 失败）在同 1 小时内再次启动失败，告警被旧配额吞掉。概率低，但与 D1 的规则不一致：

```python
dedup_clear(f'{projectid}:launch')
```

---

### G4【低·流程】审查文档的裁定状态没有落笔

`docs/code-review-v2.2.4.md` 是原样提交的，因此：

- §0 表里 **F5 仍是"低"**、§5 仍把 **F5 列在"待裁定"**，而 228633b 已采纳；
- **F8（mode 2 共用锁）与 F9（`stat -p` 两字段）** 既没做、也没有裁定记录。

按本项目惯例应有一份 `code-review-v2.2.4-response.md`（前四轮都有）。否则下一个人读到 §5 会以为 F5 还挂着，同时不知道 F8/F9 是被否决还是被遗忘。建议的最小内容就三行：F5 采纳（附理由：心跳是唯一每天都看的通道）、F8/F9 缓行（附触发条件）。

---

### G5【说明·决策项】F1 的告警在共享根因下是 N 条/小时

`{proid}:launch` 是**按项目**去重的，单点故障（某一个项目目录被清）正好一条/小时，符合设计。

但共享根因（整个 `/data` 挂载掉线、配额在文件系统级别打满）会让**所有**项目在同一轮同时启动失败 → 首轮 N 条、之后每小时 N 条。40 个项目就是 40 条/小时，足以把企微/飞书的机器人限流打满（限流后 `urlopen` 仍可能返回 200，`notify_text` 会记成"已发送"，告警静默丢失）。

三个选项，我倾向保持现状 + 知情：

| 选项 | 代价 |
|---|---|
| a) 保持按项目（现状） | 共享根因时噪音 ×N；隔离故障时信息最全 |
| b) dedup key 换成全局 `'launch'` | 一条/小时，但只看得到第一个失败的项目 |
| c) 首轮即按错误文本聚合 | 需要新机制，**不建议**（违背"不发明新原语"） |

若选 a，值得在 README 的告警段补一句"共享存储故障时会按项目数放大"，把预期写清楚；若选 b，改 2 个字符串。

---

## 3. 测试评价

**这 14 条是本项目里针对性最强的一批**，三个细节值得记：

1. `test_f6_sign_estale_refuses_run_and_finalizes_err` 用 `monkeypatch.setattr(update_db.subprocess, "Popen", forbidden)` 把"不许执行"变成**断言**，而不是只断言最终状态——假成功路径被正面堵死；
2. `test_f2_rerun_race_keeps_dash_and_silent` 把 `_get_current_pstat` 打桩成"复查时仍是 run"，专门验证**条件 UPDATE 是最后一道防线**（而不是靠复查）——这正是 F2 的论点；
3. `test_f4` 用 `threading.Timer` 在 0.3s 后回滚外部事务，真的构造了"第二写者"，没有停在"设了 PRAGMA 就算过"。

两处既有测试的改动（`db.state["pstat"] = "run"`）是**保真度提升**而非放松：`DummyDB._execute` 现在按条件与 rowcount 模拟，与生产 SQL 逐字对齐；这三条 SQL 若哪天被改得不同构，测试会因为 rowcount=0 立刻失败。

**缺口一条**：G1 没有测试。现有用例只断言 `pstat`，从不看 `etime` 的值，所以这次回归是"全绿通过"的。建议按 §G1 的验收补一条——这是本轮唯一"测试放过了一个真实回归"的地方。

---

## 4. F8/F9 状态确认

| 条目 | 状态 | 备注 |
|---|---|---|
| F8 `cron -m 2` 共用锁 | **未改**（`update_db.py:256-264`） | 保持原样可以接受：F4 的 `busy_timeout` 落地后，方案 a（去锁）的风险比之前更低，但现在做需要重跑一次"持锁时清理仍完成"的用例；不着急 |
| F9 `stat -p` 的 `stime/etime` 与 `dirstat=N` 原因 | **未改**（`update_db.py:706-710`） | 保持原样 |

两条都不影响正确性，维持"待裁定"即可——但请把裁定写进 response 文档（G4）。

---

## 5. 一句话

**F 系列落得比药方好（F2/F6 两处实施超出了我的建议），但 F6 的结构调整顺带把 `etime` 从"结束"改成了"开始"——这是本轮唯一必须修的东西，而且现有测试看不出来。** 建议 2.2.6 只做 G1 + G2 + G3（移动一行、改一句文案、加一行 `dedup_clear`），并补 §G1 的 etime 用例。

---

## 附：本轮实证

### A-1 G1：`etime` 是开始时间

```python
# work.sh: "# Live_long_and_prosper\nsleep 8\necho Live_long_and_prosper > work.sh.sign"
# row: pstat='run', pid=os.getpid()（本进程，满足 wrapper 归属守卫）
t0 = time.time(); verdict = _execute_run('P1', ws); t1 = time.time()
# 读回 etime 与 t1 比较
```
```
verdict=done  pipeline 11s  真实结束=11:28:40  入库 etime=2026-12-10 11:28:29
etime 早于真实结束: 11 秒
```

对照 2.2.4 的同一段代码（`now` 在 `communicate()` 之后）：

```
38ba015:annoeva/db/update_db.py
    proc.communicate()
    # Determine execution status
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')     ← 旧位置
```

### A-2 复验：210 passed

```
$ python -m pytest -q
210 passed in 133.99s

$ python -m pyflakes annoeva
annoeva/config/__init__.py:1:1: '.conf.add_autoconf' imported but unused   (re-export，误报)
...
```

### A-3 未被测试覆盖的读取方

```
grep -rn "etime" annoeva | grep -v pycache
  database.py:68   etime: work.sh execute end time      ← 字段定义
  update_db.py:205-215  cleanup 的 30 天边界按 etime 算  ← 第二个读取方
  update_db.py:750/768  stat 表格列
  project.py:547/560    check_work_stat 的 etime（此处仍正确：就是收尾时刻）
```
