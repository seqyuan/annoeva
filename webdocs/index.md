# annoeva

**生信分析流程的自动配置与监控系统。** 你只管把项目目录和信息表、数据准备好，annoeva 通过定时扫描自动完成配置、启动分析、跟踪状态、失败告警。

本站把 annoeva **每一步的逻辑判断和使用方式**写成可查阅的在线文档，配流程图。核心设计一句话：

> **人声明意图，守护进程执行。** 操作员通过 `addproject` / `rerun` / `delete` 声明意图，cron 每 18 分钟扫描一次并接手执行；状态真相源是一个 SQLite 表。

## 项目生命周期总览

```mermaid
flowchart TD
    A["annoeva addproject<br/>登记项目 workdir"] --> B["pstat = '-' 等待<br/>dirstat/info/data/autoconf = N"]
    B --> C{"cron 每 18 分钟扫描<br/>目录齐备？info.xlsx 就位？GO.sign 就位？"}
    C -->|缺任一| B
    C -->|全部就绪| D["autoconf worker<br/>生成 autoconf.sh / work.sh"]
    D -->|配置成功 autoconf=Y| E["run wrapper<br/>执行 work.sh（pstat=run）"]
    D -->|配置失败 autoconf=err| F["每轮扫描自动重试<br/>webhook 告警一次"]
    F --> D
    E -->|退出码 0 且 sign 写入| G["pstat = done"]
    E -->|失败或无法核实| H["pstat = err<br/>webhook 告警"]
    H -->|人工修复后 rerun| B
    G -->|30 天后 cron -m 2| I["归档 CSV 并清理记录"]
```

!!! warning "err 不等于失败"
    `err` 的准确语义是「**扫描器无法核实项目仍在运行，且没有成功标记**」。流程可能仍在别处正常推进（例如 SGE 作业在计算节点上跑）。详见 [状态机](states.md) 与 [故障排查](troubleshooting.md)。

## 快速开始

```bash
pip install annoeva

# 初始化 ~/.annoeva/ 并注册 crontab（每 18 分钟扫描 + 每月清理）
annoeva conf

# 登记一个项目（workdir 必须含 info/ Filter/ Analysis/ 子目录）
annoeva addproject -p XS05KF23080-21 -t scrna -d /path/to/project

# 上传 info/info.xlsx 与数据后创建 Filter/GO.sign，剩下的交给 cron
annoeva stat            # 随时查看全局状态
annoeva stat -p XS05KF23080-21   # 单项目详情 + 错误日志尾部
```

## 本站导航

| 分区 | 内容 |
|---|---|
| [安装与初始化](install.md) | pip 安装、`annoeva conf`、crontab 注册、目录要求 |
| [配置说明](config.md) | `annoeva.yaml` 全部配置键：autoconf / cronnode / webhook / kill_hook / 超时 |
| [状态机与字段](states.md) | 数据库 17 个字段、状态流转图、`check_work_stat` 判定流程 |
| [命令详解](commands/addproject.md) | 每个命令的参数、逻辑判断分支、退出码、使用示例 |
| [rerun 与 sign 契约](commands/rerun.md) | **sign 优先规则**、交接班工作流、如何强制真正重跑 |
| [故障排查](troubleshooting.md) | err 但流程在跑、wrapper.log 解读、锁占用、跨节点盲区 |

## 版本

当前文档对应 `v2.3.0`（含 rerun sign 契约）。历史变更见 [更新日志](changelog.md)。
