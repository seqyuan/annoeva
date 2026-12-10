# delete — 删除项目

## 用法

```bash
annoeva delete -p <project_id>
```

从监控系统**永久删除**项目记录，停止一切监控。退出码：`0` 删除成功；`1` 中止（项目不存在 / 进程无法终止），**中止时记录保留**。

## 逻辑判断

```mermaid
flowchart TD
    A["delete -p X"] --> B{"项目存在？"}
    B -->|否| B1["打印 not found，exit 1"]
    B -->|是| C["调用 kill_hook（若配置）<br/>+ 身份校验后终止 work.sh 进程树"]
    C --> D{"kill 结果？"}
    D -->|FAILED| D1["中止 exit 1，记录保留<br/>（绝不能让在跑流程失去追踪）"]
    D -->|KILLED / NOT_RUNNING| E{"autoconf=running？"}
    E -->|是| F["终止 autoconf worker"]
    F -->|失败| D1
    F -->|成功| G
    E -->|否| G["DELETE 该行，提交，exit 0"]
```

## 安全约定

- **先杀后删**：kill 失败绝不删行——否则一个还在写 Analysis 的流程变成完全无追踪的孤儿，这是最坏结局。
- kill **不以 pstat='run' 为前提**：err 行也可能挂着活着的 hung 执行者。
- 身份校验三态（KILLED / NOT_RUNNING / FAILED）与 [rerun](rerun.md) 完全一致；`AccessDenied` 验不了身份 → FAILED → 中止。
- kill_hook 无条件先调（SGE 孤儿作业在节点重启后仍可能存在，本地进程表看不到）。

!!! danger "err 但流程在跑时，delete 比 rerun 更危险"
    若执行者在扫描节点看不见的地方（跨节点 / AccessDenied），kill 会判 NOT_RUNNING 而删除「成功」——流程继续跑，但再没有任何记录追踪它。**先按[故障排查](../troubleshooting.md)核实进程与作业，再决定删除。**

## 与 rerun 的选择

| 意图 | 命令 |
|---|---|
| 修复后重跑 / 交接班判 done | `rerun` |
| 项目作废、不再监控 | `delete` |
| 只是想让 stat 清爽 | 什么都不做，月度 `cron -m 2` 自动归档清理 |
