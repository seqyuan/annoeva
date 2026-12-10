# annoeva

## 项目概述
annoeva 是一个用于生物信息分析流程的自动配置和监控系统。它通过规范化的目录结构和配置文件，实现了生物信息分析流程的自动化管理。

## 主要功能
- 自动监控项目准备状态
- 自动配置和执行分析流程
- 项目状态跟踪和统计
- 失败项目重运行
- 定期维护和清理
- 自动配置路径管理
- 配置文件管理
- 彩色状态显示

## 安装
```bash
pip install annoeva
```

## 使用说明

### 查看版本信息
```bash
annoeva --version
annoeva version
```

### 添加项目
```bash
annoeva addproject -p <project_id> -t <pipeline_type> -d <workdir>
```
参数说明：
- `-p/--projectid`: 项目唯一标识符（可选，如：'XS05KF23080-21'）
- `-t/--pipetype`: 分析流程类型（默认：'scrna'）
- `-d/--workdir`: 项目工作目录（必须包含info/, Filter/, Analysis/子目录）

功能说明：
- 将新项目添加到监控系统中
- 系统会自动检测项目目录中的info/info.xlsx和Filter/GO.sign文件
- 当两个文件都存在时，自动开始分析流程

### 查看项目状态
```bash
annoeva stat [-p <project_id>]
```
参数说明：
- `-p/--projectid`: 查看指定项目的详细状态（可选）

功能说明：
- 不指定项目ID时：显示所有项目的汇总统计信息，包含彩色状态显示
  - `err` 状态显示为粉红色
  - `done` 状态显示为淡蓝色
- 指定项目ID时：显示该项目的详细状态，包括工作目录、进程ID、错误日志等

### 重运行项目
```bash
annoeva rerun -p <project_id> [-a]
```
参数说明：
- `-p/--projectid`: 需要重运行的项目ID
- `-a/--all`: 从自动配置开始重新运行，并重置 dirstat/info/data 状态让 cron 重新扫描（可选标志）

**sign 优先规则（不加 `-a` 时）**：rerun 先检查 `Analysis/work.sh.sign`——
- **sign 存在**：直接判定 `done`（etime 取 sign 的修改时间），**不终止进程、不触发 kill_hook、不删除任何日志、不重跑**。sign 既可以是流程尾部自己写的，也可以是交接班时人为创建的（即使 work.sh 的多步骤尚未跑完、或流程已在别处处理完毕）。项目已是 done 时为空操作。
- **sign 不存在**：走原有重置路径（pstat='-'），下一轮 cron 重新执行 work.sh。
- 因此**想真正重跑一个已有 sign 的项目，必须先删除 `work.sh.sign`，或使用 `-a`**。人为补录完成时间请用 `touch -d 'YYYY-MM-DD HH:MM:SS' work.sh.sign` 创建 sign，否则 etime 记为创建时刻。

信息搜集表或数据传错的处理流程（两者机制完全对称）：
1. 信息表错：删除（或替换）`info/info.xlsx`；数据错：删除 `Filter/GO.sign`，更换数据后重建 GO.sign（数据必须完整就位后再建 sign，系统只检测存在性不校验内容）
2. 执行 `annoeva rerun -p <project_id> -a`（只删文件不 rerun -a 无效：DB 缓存的 Y 状态不会自动失效）
3. 项目回到 `-` 等待状态；缺失的文件重新上传后 cron 自动检测并继续分析，无需再次手动操作；未删除的文件（如 info.xlsx 正确时）重扫会自动置回 Y，不必重传

`-a` 会清理上一轮的 `work.sh.sign/.o/.e`，避免旧 sign 文件把失败的重跑误判为 done；不加 `-a` 的重置路径只清理 `.o/.e`（sign 此时必不存在）。运行中的项目会先验证进程身份再终止，防止误杀 pid 复用后的无关进程（sign 优先判 done 的分支不终止任何进程）。项目不存在或进程无法终止时 rerun 中止并返回退出码 1（状态不被重置）。

### work.sh 包装与手动执行 autoconf.sh
autoconf.sh 的命令链末尾内置了 `annoeva decosh <work.sh>`（幂等包装子命令），因此**即使手动执行 `sh autoconf.sh`，生成的 work.sh 也自带头尾包装**（计时头、成功标记、sign 写入）。旧版本生成的 autoconf.sh 没有此行，`annoeva run` 执行前的幂等自愈会补上包装，两道防线互为备份。也可单独手动调用：`annoeva decosh /path/to/Analysis/work.sh`。

**运行逻辑详解：**
1. **进程终止**：如果项目正在运行（pstat='run'），会调用 `kill_process_tree()` 终止整个进程树
2. **状态重置**：
   - 将项目状态重置为待运行（pstat='-'）
   - 清空开始时间和结束时间
   - 设置运行次数为2
3. **完全重置**（使用 `-a` 参数时）：
   - 重置自动配置状态（autoconf='N'）
   - 清空配置错误日志
   - 重置运行次数为0
4. **数据库提交**：所有更改立即提交到数据库

### 运行项目
```bash
annoeva run -p <project_id> -w <worksh_path>
```
参数说明：
- `-p/--projectid`: 项目ID
- `-w/--worksh`: work.sh文件路径

退出码：0 = 没有失败（含锁被占用、未执行任何操作）；1 = err。**0 不保证本次跑过**：外部调度器如需“跑过且成功”的语义，不能只依赖退出码（例如 `annoeva run ... && next-step` 在锁被占用时也会推进 next-step）。

**运行逻辑详解：**
1. **脚本执行**：
   - 创建标准输出和错误输出文件（.o和.e文件）
   - 使用 `subprocess.Popen` 执行work.sh脚本
   - 等待脚本执行完成
2. **状态判断**：
   - 返回码为0且work.sh.sign成功标记已写入时状态为'done'，否则为'err'
3. **数据库更新**：
   - 仅当项目状态为'run'且 pid 属于本次 wrapper（即 cron 启动的运行）时，才写入最终状态和结束时间
   - 手动执行（如 err 项目修好后直接 `annoeva run`）**不写状态**，会打印“未写入项目状态”提示；正式重跑请用 `annoeva rerun -p <project_id>`

### 删除项目
```bash
annoeva delete -p <project_id>
```
参数说明：
- `-p/--projectid`: 需要删除的项目ID

功能说明：
- 从监控系统中永久删除指定项目
- 停止对该项目的所有监控活动
- 从数据库中移除项目记录
- 运行中的进程无法验证身份或无法终止时，删除中止并返回退出码 1（记录保留，不会让在跑流程失去追踪）

### 定时任务
```bash
annoeva cron -m <mode>
```
参数说明：
- `-m/--mode`: 定时任务模式
  - 1: 项目状态更新和自动执行（默认）
  - 2: 清理旧项目记录

**模式1详细流程：**
1. **项目状态检查**：遍历所有状态为'run'或'-'的项目
2. **目录状态检查**：验证info/、Filter/、Analysis/目录是否存在
3. **文件状态检查**：检查info/info.xlsx和Filter/GO.sign文件
4. **自动配置执行**：当文件和目录都准备好时，执行autoconf程序
5. **工作脚本执行**：配置成功后，自动执行work.sh脚本
6. **状态监控**：持续监控运行中的项目状态

**模式2功能**：
- 清理一个月前已成功完成或失败的项目记录
- 减少annoeva stat命令的输出量
- 建议通过crontab每月1号执行

### 添加自动配置路径
```bash
annoeva pautoconf -a <autoconf_path> -t <pipetype>
```
参数说明：
- `-a/--autoconf_path`: 自动配置文件路径
- `-t/--pipetype`: 产品类型标识符（默认：'scrna'）

功能说明：
- 为指定的产品类型添加自动配置路径
- 更新配置文件以支持新的分析流程类型
- 成功添加后会显示配置信息

### 查看配置文件
```bash
annoeva conf
```
功能说明：
- 显示当前配置文件的路径
- 用于调试和验证配置设置

## 核心模块功能详解

### 项目状态管理模块 (Project)
**主要功能：**
- `check_dirstat()`: 检查项目目录结构完整性
- `check_info()`: 验证客户信息文件存在性
- `check_data()`: 确认数据准备完成状态
- `autoconf_exe()`: 执行自动配置程序
- `at_sh_v2()`: 启动工作脚本执行
- `check_work_stat()`: 监控工作脚本执行状态

**状态流转：**
```
初始状态(-) → 目录检查(Y) → 文件检查(Y) → 自动配置(Y) → 执行中(run) → 完成(done)/错误(err)
```

### 自动配置模块 (autoconf_exe)
**执行逻辑：**
1. 检查前置条件：info='Y' 且 data='Y'
2. 获取对应类型的自动配置程序路径
3. 生成autoconf.sh脚本并执行
4. 检查执行结果（查找"Live_long_and_prosper"标志）
5. 成功时生成work.sh脚本，失败时记录错误

### 工作脚本执行模块 (at_sh_v2)
**执行逻辑：**
1. 检查前置条件：autoconf='Y' 且 pstat='-'
2. 调用annoeva run命令执行work.sh
3. 更新项目状态为运行中（pstat='run'）
4. 记录进程ID和开始时间

### 状态监控模块 (check_work_stat)
**监控逻辑：**
1. 检查进程是否仍在运行
2. 进程结束时检查work.sh.sign文件
3. 存在标志文件时补记状态为'done'
4. work.sh失败时优先由annoeva run根据退出码和sign文件写入'err'
5. 如果进程不存在、没有sign文件且宽限后仍未写入终态，则标记为'err'

## 项目结构要求
每个项目目录必须包含以下子目录：
- `info/`: 存放客户信息表info.xlsx
- `Filter/`: 存放分析所需数据，数据整理齐全后需要有GO.sign标志文件（注意大写，Linux 区分大小写）
- `Analysis/`: 分析结果输出目录

## 自动执行流程
1. 添加项目后，系统会持续监控项目目录
2. 当检测到info/info.xlsx和Filter/GO.sign文件都存在时
3. 根据项目类型调用对应的autoconfig程序
4. 生成work.sh脚本并自动执行
5. 记录执行状态到数据库
6. 用户可通过stat命令查看项目状态

## 配置管理
系统会自动创建和管理以下配置文件：
- `~/.annoeva/annoeva.yaml`: 主配置文件
- `~/.annoeva/projects.db`: 项目数据库
- 自动配置路径映射表

集群环境建议：
- `ANNOEVA_HOME` 环境变量可改指存储域（默认 `~/.annoeva`）；存储域应位于可靠的本地文件系统（SQLite WAL 与文件锁依赖本地盘语义，是否满足由部署方自行保证，软件不做运行时检查）
- `cronnode` 配置限制 cron 只在指定节点执行（人工 stat/rerun/delete 不受限）
- `autoconf_timeout_seconds`（默认 600）：autoconf 超时判 err 并告警
- `kill_hook: {scrna: /path/hook.sh}`：rerun/delete 终止本地进程前先调用钩子（入参 proid workdir pid），用于 qdel 等调度器侧清理；钩子失败仅警告不阻断本地 kill
- `annoeva run --force`：跳过项目执行锁强制执行（会截断在跑任务的 .o/.e 日志，慎用）
- `cron -m 2`：归档并删除结束超过 30 天的 done/err 项目（CSV 存于 `ANNOEVA_HOME/archive/`）
- `annoeva doctor`：检查存量可疑 workdir（相对路径/目录缺失），不自动迁移

## 报错 webhook 通知（可选）
在 `~/.annoeva/annoeva.yaml` 中配置 webhook 机器人地址后，项目**首次进入 err 状态**时自动推送告警（含主机名、项目号、出错阶段、日志路径及 stderr 末尾 5 行）：

```yaml
webhook:
  url: https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx
```

- url 留空或不配置则完全跳过通知，无任何开销
- 仅在状态跃迁到 err 时通知一次，autoconf 重试失败不会重复轰炸
- 支持企业微信/飞书/钉钉（按 URL 域名自动适配格式），其他地址发送通用 `{"text": ...}`（Slack 兼容）
- 发送失败（5 秒超时）仅打印日志，绝不影响 cron 扫描
- 启动失败（如 Analysis/ 被删、挂载只读、配额打满）也会告警，按项目每小时去重一次；**共享存储故障时告警数会按受影响项目数放大**（N 个项目 = N 条/小时），此时 `annoeva stat` 的红色 `errors: N` 是聚合信号

## 定时任务设置建议
```bash
# 每18分钟更新项目状态
*/18 * * * * /path/to/annoeva cron -m 1

# 每月1号清理旧项目
0 0 1 * * /path/to/annoeva cron -m 2
```

## 状态说明
- **dirstat**: 目录状态 [Y|N] - 项目目录结构是否完整
- **info**: 信息文件状态 [Y|N] - info.xlsx文件是否存在
- **data**: 数据状态 [Y|N] - 数据准备是否完成
- **autoconf**: 自动配置状态 [Y|N|err] - 自动配置是否成功
- **pstat**: 进程状态 [run|done|err|-] - 工作脚本执行状态
  - `-`: 待运行
  - `run`: 运行中
  - `done`: 执行完成
  - `err`: 执行错误
