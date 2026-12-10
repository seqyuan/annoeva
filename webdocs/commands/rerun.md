# rerun — 重跑与 sign 契约

## 用法

```bash
annoeva rerun -p <project_id>        # sign 优先：有 sign 判 done，无 sign 重置重跑
annoeva rerun -p <project_id> -a     # 全量重跑：从 autoconf 开始，重置 dirstat/info/data
```

| 参数 | 说明 |
|---|---|
| `-p/--projectid` | 项目 ID，必填 |
| `-a/--all` | 全量重置（autoconf=N、dirstat/info/data=N、run_num=0），让 cron 重新扫描触发文件 |

退出码：`0` 成功（含 sign→done 与 done 空操作）；`1` 中止（项目不存在 / 进程无法终止）。**中止时状态不被重置。**

## 总决策流程

```mermaid
flowchart TD
    A["rerun -p X"] --> A0{"项目存在？"}
    A0 -->|否| X1["打印 not found，exit 1"]
    A0 -->|是| B{"加了 -a？"}
    B -->|否| C{"work.sh.sign 存在？"}
    C -->|存在| S1{"pstat 已是 done？"}
    S1 -->|是| S2["空操作，exit 0"]
    S1 -->|否| S3["直接判 done<br/>etime = sign 的 mtime（读不到则 now）<br/>不 kill、不触发 kill_hook、不删日志、不重跑<br/>清 work 告警去重 + 发审计通知"]
    C -->|不存在| K["进入重置路径（下方）"]
    B -->|是| K
    K --> K1["调用 kill_hook（若配置）<br/>+ 身份校验后终止 work.sh 进程树"]
    K1 --> K2{"kill 结果？"}
    K2 -->|FAILED 无法终止| X2["中止，exit 1，状态不动"]
    K2 -->|KILLED / NOT_RUNNING| K3{"autoconf=running？"}
    K3 -->|是| K4["终止 autoconf worker<br/>失败则中止 exit 1"]
    K3 -->|否| K5
    K4 --> K5["删除旧产物：<br/>-a：.sign/.o/.e　　无 -a：仅 .o/.e"]
    K5 --> K6["重置：pstat='-'，stime/etime 清空<br/>pid=0，p_args 清空，run_num=2，conf_pid=0"]
    K6 --> K7{"-a？"}
    K7 -->|是| K8["dirstat/info/data/autoconf=N<br/>conf_stde 清空，run_num=0<br/>检查触发文件并提示复用/等待"]
    K7 -->|否| K9{"刚杀过 autoconf worker？"}
    K9 -->|是| K10["autoconf 置 N（避免下轮误判 err 告警）"]
    K9 -->|否| K11
    K10 --> K11["清 work/autoconf/launch 告警去重<br/>发 rerun 审计通知，exit 0"]
    K8 --> K11
    K11 --> W["下一轮 cron（≤18 分钟）自动执行 work.sh"]
```

## sign 优先规则（不加 `-a`）

**`work.sh.sign` 是权威完成证据**——它既可以是流程尾部自己写的，也可以是**操作员交接班时人为创建的**（即使 work.sh 的多步骤尚未跑完、或流程已在别处处理完毕）。

| 当前 pstat | sign 存在 | 行为 |
|---|---|---|
| `err` | 是 | → `done`（etime=sign mtime），**不终止任何进程** |
| `run` | 是 | → `done`，正在跑的进程不受干扰，让它自然收尾 |
| `-` | 是 | → `done` |
| `done` | 是 | 空操作，返回成功 |
| 任意 | 否 | 走重置路径，下轮 cron 重跑 work.sh |

三个设计要点：

1. **sign 分支在 kill/hook 之前**。判 done 绝不能触发 `qdel` 钩子或杀掉正在别处收尾的流程——这是交接班场景的正确性条件。判完后旧 wrapper 继续跑完也无害：它结尾的状态 UPDATE 带 `pstat='run'` 守卫，不会命中，只打印一句「未写入项目状态」。
2. **etime 取 sign 的 mtime**，不是当前时间。月度清理按 etime 算 30 天归档，补录旧项目不能把它的寿命从今天重算。
3. **UPDATE 带 `pstat IN ('run','-','err')` 守卫**，并发修改时不写入，返回失败。

### 交接班工作流（线下已处理完 / 流程在别处跑） {#handover}

```bash
# 1. 确认流程已在别处完成，或决定让它自然跑完
qstat | grep <项目关键字>          # 调度器侧核实（如适用）

# 2. 人为创建完成标记；补录真实完成时间用 -d
touch -d '2026-12-10 18:30:00' /path/to/project/Analysis/work.sh.sign
#    （不带 -d 则 etime 记为创建时刻）

# 3. 一条命令对齐状态：不 kill、不删日志、不重跑
annoeva rerun -p <project_id>

# 4. 确认
annoeva stat -p <project_id>       # pstat: done，etime 为你补录的时间
```

### 想真正重跑一个已有 sign 的项目？

sign 存在时 rerun 只会把它确认为 done。要强制重跑，二选一：

```bash
# 方式一：先删 sign，再 rerun（保留 autoconf 配置，只重跑 work.sh）
rm /path/to/project/Analysis/work.sh.sign
annoeva rerun -p <project_id>

# 方式二：全量重跑（重新生成配置，重新扫描触发文件）
annoeva rerun -p <project_id> -a
```

!!! warning "为什么 -a 仍然删 sign"
    `-a` 是显式全量重跑。保留旧 sign 会打开一个假 done 窗口：新 wrapper 若在 `_execute_run` 自己删 sign 之前崩溃，扫描器会拿**上一轮**的 sign 判本轮 done。所以 `-a` 路径删除 `.sign/.o/.e` 三件套；不加 `-a` 的重置路径只删 `.o/.e`（sign 此时必不存在）。

## 信息表 / 数据传错的处理流程

两者机制完全对称：

1. **信息表错**：删除（或替换）`info/info.xlsx`；**数据错**：删除 `Filter/GO.sign`，更换数据后重建 GO.sign（数据必须完整就位后再建 sign）。
2. 执行 `annoeva rerun -p <id> -a`。只删文件不 rerun -a 无效：DB 缓存的 Y 状态不会自动失效。
3. 项目回到 `-` 等待状态；缺失文件重新上传后 cron 自动检测并继续，无需再次手动操作。未删除的文件（如 info.xlsx 本来正确）重扫会自动置回 Y，不必重传。

## kill 的安全约定（重置路径）

- **kill 不以 `pstat='run'` 为前提**：err 行也可能挂着活着的（hung）执行者，跳过 kill 会制造无追踪孤儿。
- 先按 DB pid 做**身份校验**（cmdline 必须匹配本项目 work.sh），pid 被复用则拒绝直接 kill，转全表扫描。
- `AccessDenied` 无法验证身份 → **REFUSED → FAILED → 中止**。「验不了」绝不等于「没在跑」。
- 三态结果：`KILLED`（已终止）/ `NOT_RUNNING`（确认无进程，可继续）/ `FAILED`（中止，请人工排查）。
- 运行中的 autoconf worker 同样先终止；终止失败则整个 rerun 中止。

## 审计与告警

- 每次**成功** rerun 发 webhook 审计：host、项目、目录、操作模式、原状态（sign→done 分支发 `rerun→done` 审计）。中止不发（没采取任何动作）。
- 成功 rerun 清除 work/autoconf/launch 三类告警去重——下一次失败是**新事件**，立即告警，不等 24 小时窗口。
