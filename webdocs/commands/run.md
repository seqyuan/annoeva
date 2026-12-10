# run — 执行流程

## 用法

```bash
annoeva run -p <project_id> -w <worksh_path> [--force]
```

| 参数 | 说明 |
|---|---|
| `-p/--projectid` | 项目 ID |
| `-w/--worksh` | work.sh 路径 |
| `--force` | 跳过每项目执行锁（**危险**：可能截断在跑任务的 .o/.e 日志） |

!!! note "这是内部命令"
    正常运维**不需要手动 run**。cron 扫描会自动派发 run wrapper；人工干预请用 `rerun`。手动 run 的结果**不写入项目状态**（所有权守卫不命中），只打印提示。

退出码：`0` = 没有失败（**含锁被占用、什么都没执行**）；`1` = err。
**0 不保证本次跑过**：外部调度器如需「跑过且成功」语义，不能只依赖退出码。

## 执行流程

```mermaid
flowchart TD
    A["run -p X -w work.sh"] --> B{"--force？"}
    B -->|是| E["跳过锁，直接执行"]
    B -->|否| C{"抢每项目 flock<br/>ANNOEVA_HOME/locks/X.lock"}
    C -->|被占用| C1["打印「正在执行…如确需请加 --force」<br/>不执行、不写库，exit 0"]
    C -->|拿到| E
    E --> F["decorate_shell 幂等自愈：<br/>未包装的 work.sh 补上头尾包装"]
    F --> G["删除残留 work.sh.sign"]
    G --> H{"删除成功？"}
    H -->|ESTALE/EROFS/EACCES| H1["不执行 work.sh<br/>把真实原因写入 .e，判 err"]
    H -->|成功/本来就没有| I["/bin/bash work.sh<br/>stdout→.o　stderr→.e（'w' 截断式）"]
    I --> J["等待结束 + sleep 3 让文件系统落定"]
    J --> K{"退出码=0 且 sign 存在？"}
    K -->|是| L["verdict = done"]
    K -->|否| M["verdict = err，打印 .e 路径"]
    L --> N["所有权守卫写库：<br/>UPDATE … WHERE pstat='run' AND pid=本进程"]
    M --> N
    N --> O{"rowcount=1？"}
    O -->|是| P["写入终态 + etime<br/>done 清告警去重 / err 发一次告警"]
    O -->|否| Q["打印「未写入项目状态」<br/>（手动执行 / 状态已变更 / 行已删除）"]
    H1 --> N
```

## 关键逻辑

### 锁与拒绝

- 锁在**本地磁盘**（绝不在 NFS workdir 上），flock 非阻塞；持有者进程死亡时 OS 自动释放。
- 拒绝分支**什么都不做**：不执行、不碰 .o/.e、不写库。那句「将截断在跑任务的日志」是**对 --force 的警告**，不是已发生的事实。
- 拒绝消息会进 `Analysis/wrapper.log`（cron 派发时 wrapper 的 stdout/stderr 重定向于此）。

### sign 判定

- work.sh 的尾部包装（`decosh`）在**整条命令链全部成功**时写入 `work.sh.sign`，然后 `sleep 10`。
- 执行前必删残留 sign：上一轮的 sign 绝不能给本轮判卷。
- 删不掉（NFS ESTALE 等）→ **拒绝执行**并判 err——带着旧 sign 跑会把失败记成成功。

### 所有权守卫

只有「项目仍是 run 且 pid 属于本 wrapper」（即 cron 启动的那次）才写终态。这保证：

- 并发 rerun 杀掉旧 wrapper 后启动的新运行，不会被旧 wrapper 的收尾覆盖；
- 手动 run 不污染状态（扫描器会通过进程/sign 检测自行收尾）。

### 日志去向

| 文件 | 内容 | 打开方式 |
|---|---|---|
| `work.sh.o` / `work.sh.e` | **流程本体**的 stdout / stderr | 每次执行 `'w'` 截断 |
| `wrapper.log` | **annoeva wrapper 自己**的输出：锁拒绝、traceback、未写状态提示、webhook 失败 | 追加，1MB 轮转一代（.1） |
