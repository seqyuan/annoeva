# 对审查 v1.4.0（C1–C26）的裁定回应

- 日期：2026-12-09
- 回应对象：`docs/code-review-v1.4.0.md`（基线 d108726，实际代码已是 2.0.0）
- 裁定原则：**真实且便宜的修；错误的驳回；为百项目规模预支复杂度的缓行**。程序保持简洁是硬约束。
- 关键主张均经本机实证（见文末）。

---

## 一、必须修（真实、低成本、高价值）——采纳 18 项

| 条目 | 实证结论 | 修法（取最简） |
|---|---|---|
| **C2** 清理调度撞车 | `*/18` 含 :00，与 `0 0 1 * *` 每月必然同分钟抢锁，cleanup 可能整月跳过——**真实功能 bug** | 改 `7 3 1 * *`，一行 |
| **C8** 配置追加覆盖 | 实测 PyYAML 重复 key 后者胜：webhook 被清成 None——**最阴险的一条**，且与 C3 叠加后故障完全不可见 | load → setdefault → safe_dump，禁止文本追加 |
| **C4** 日志尾全量读 | `f.read()` GB 级 .e 可 OOM 掉整轮扫描，违反单点不伤全局 | seek 尾部 16KB 再切行 |
| **C6** token ≠ 执行者 | **实测 `vim work.sh` / `tail -f work.sh`（本体）仍命中**——B6 只修了 .e/.o 子串，本体 token 相等是残留缺口，reviewer 抓得准 | 执行者形状：argv[0] ∈ {sh,bash,dash} 且末参 realpath==worksh，或 annoeva 入口 + ('-w', worksh) 相邻对；autoconf 同理三元组 |
| **C5** 钩子拿裸 pid | 全库最强调防误杀，唯 kill_hook 绕过校验——qdel 按复用 pid 删别人作业 | 先 resolve 验明，验不过不调钩子 |
| **C16** sh 执行 bash 脚本 | 生成头 `#!/bin/bash`，执行器 `/bin/sh`（Ubuntu=dash），bash 语法必崩 | 统一 /bin/bash，两处 |
| **C7** crontab 写入 | os.popen 不看返回码，中断留半截表——唯一可能毁用户全局配置的代码 | subprocess.run(input=全表) + 返回码检查 + 写前备份 |
| **C10** cronnode 静默死 | 短名 vs FQDN 永不相等；print 进 cron 黑洞 | hostname 归一比较 + 拒绝时 notify_text（复用 1h 去重）+ crontab 行带 env ANNOEVA_HOME |
| **C1** 脚本原地截断 | sh 按偏移增量读脚本，重写在执行中=命令串位 | os.replace 原子落盘（执行中的 sh 持有旧 inode，天然安全）+ 生成前查 running 拒绝 |
| **C20** 不杀 autoconf worker | 第四批引入 worker 后 delete/rerun 只杀 work.sh——遗留 worker 继续写已删项目目录 | delete/rerun 补杀 worker（cmdline_matches_autoconf 已有） |
| **C15** kill 布尔语义 | 重启后 pid 复用 → pid_exists=True → delete/rerun 永久拒绝，实际无 pipeline 在跑 | 三态返回（KILLED/NOT_RUNNING/FAILED），NOT_RUNNING 放行 |
| **C9** WHERE ?=? | 语义错误确认，无调用者 | **直接删除函数**（简洁优先，不修死代码） |
| **C23** ALTER 竞态 | 双进程首启新库一个崩 | try/except OperationalError: pass，一行 |
| **C17** 写侧编码 | 读侧 utf-8 写侧裸 open，GBK locale 写崩 | 补 encoding='utf-8'，两处 |
| **C25** 死数据进 wheel | 实证：两个 0 行 projects.db 被 git 跟踪且在 include；alldb_init.py 相对路径造库 | git rm + .gitignore + include 移除 + 删 alldb_init.py |
| **C11（廉价部分）** | 0 项目扫描不写心跳、cron 整体消失无信号——属实 | pass_start/pass_end 心跳（原子写）+ **stat 表头红字警告**（值班天天看 stat，这就是最便宜的死人开关）。**不做外部监控服务** |
| **C22** stat -p 信息不足 | worker 化后卡 running 的 autoconf 不可见 | 补 autoconf/conf_pid + err 时打印 .e 尾（复用 C4 修复） |
| **C21** cron 邮件风暴 | 有 mailer 的机器每 18 分钟一封信 | 非 tty 静音例行提示（两处噪音 print），真问题走 webhook |

附带采纳：附录 2 的 `from_series` 统一 `pd.isna → None` 规整（一行防御）；C19 的 workdir UNIQUE 索引（一行兜底，并发部分见"缓行"）。

## 二、错误的意见——驳回 2.5 项

### C3 之三"首次失败静默"：**事实错误**

实证：`retry_flags = ['--retry'] if self.autoconf == 'err' else []`。`--retry` 仅在**先前态已是 err**（即首次失败早已通知过）时传递。首次失败 N→running→err 恒通知。reviewer 把"重试静默"误读成"首次静默"，其修法 3"首次 err 无论 retry 与否都发"会造成**每次重试都告警**——恰好复活我们已消灭的轰炸。驳回。

### C3 之一"重试上限 3 次"：**违背既定工作流决策，且与 C18 自相矛盾**

无限重试是 v1.3.0 评审中与用户明确裁定的设计：**项目管理直接覆盖正确的 info.xlsx，err 重试自动恢复，值班零操作**。上限 3 意味着坏表 54 分钟内烧完重试额度，而新表往往数小时后才到——之后必须人工 rerun，正是用户否决过的负担。
更要害的是自相矛盾：**C18 抱怨半截上传"必错且需人工"——恰恰是无限重试让它自愈**（err→下轮文件已完整→重试成功）。采纳 C3 的上限就会亲手制造 C18 抱怨的人工介入。两条意见互斥，取重试语义、弃上限。

### C18 的"必错且需人工"：**结论错误**

如上，半截上传在 err 可重试语义下 1–2 周期自愈。`size > 0` 一行检查可采纳（挡 0 字节）；"mtime 早于本轮扫描 + info_seen_ts 列"是为罕见场景加列加机制——**过度设计，驳回**。

### C24 半错：诊断对，修法方向反了

run_num 语义确实已死。但修法应是**删掉 `run_num==0` 的 decorate 分支**（decosh 链 + run() 自愈两道防线已足够），而不是"做成真计数器 + stat 展示"——给死字段发明新功能违背简洁原则。采纳删除，驳回计数器。

## 三、夸大 / 缓行——保持简洁

| 条目 | 裁定 |
|---|---|
| **C3 崩溃循环告警去重** | C3 唯一值得采纳的部分（设计文档已声明此已知边界）。按 (proid, stage) 24h 去重，复用现有 dedup。采纳这一个点，不采纳整条 |
| **C11 完整 dead-man's switch** | 外部监控服务对本工具是过度工程。stat 警告 + pass 心跳已覆盖值班可见性；真死人开关属于集群监控体系职责，不属于 annoeva |
| **C12 进程表索引 / C13 两阶段宽限** | 百项目规模才痛，reviewer 自己也放批次七。同意缓行：先落 C11 的 pass 耗时埋点，**有数据再决定**。现在做 = 为想象中的规模改签名传索引 |
| **C14 claim/pid 非原子** | 已分析过：秒级失败任务下轮收敛（≤18 分钟），状态机不卡死。把 claim 挪进 wrapper 是架构级 churn，换一个边缘场景的 18 分钟延迟——**不值得，驳回** |
| **C19 并发插入竞态** | 两个人同一秒 addproject 同一目录的概率，配不上为它做事务。UNIQUE 索引一行兜底采纳；Analysis 软链 realpath 比较缓行 |
| **C26 异常面过窄** | worker 崩溃有 wrapper.log traceback + 告警兜底，可诊断非静默。顺手改可以，不算必要 |

## 四、版本与批次修正

reviewer 建议 1.4.1/1.5.0/1.6.0——**基线已过期**：worker 化已随 2.0.0 发布。修正：
- **2.1.0**：本回应"必须修"18 项 + C3 去重 + C18 size>0 + C24 删分支（一次收拢，互相独立小改）
- 缓行项待 C11 埋点数据说话，不预排版本

## 五、实证记录

```
C6: cmdline_matches_worksh(['vim', worksh], worksh) → True   # 残留缺口确认
C8: yaml.safe_load(真实配置+追加默认块)['webhook'] → {'url': None}
C3: retry_flags 条件 = self.autoconf == 'err'                # 首次失败必通知
C2: line1 */18（含 :00）vs line2 '0 0 1 * *'                 # 每月撞车确认
C9: WHERE ? = ? 确认；C25: git ls-files 含两个 projects.db + include 确认
C16: 生成头 #!/bin/bash vs Popen(['/bin/sh', ...]) 确认
```

## 六、总评

本轮审查质量高：C2/C8/C4/C6/C5 五条是前四轮漏掉的真问题，尤其 C6 证明 B6 的修复不彻底、C8 是能静默清空全部告警配置的阴险 bug。但 C3 的核心修法与用户既定工作流冲突且内部自相矛盾，C12–C14 属规模预支。**采纳其证据，拒绝其部分药方。**
