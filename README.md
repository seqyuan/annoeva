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

## 安装
```bash
pip install annoeva
```

## 使用说明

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
- 系统会自动检测项目目录中的info/info.xlsx和Filter/go.sign文件
- 当两个文件都存在时，自动开始分析流程

### 查看项目状态
```bash
annoeva stat [-p <project_id>]
```
参数说明：
- `-p/--projectid`: 查看指定项目的详细状态（可选）

功能说明：
- 不指定项目ID时：显示所有项目的汇总统计信息
- 指定项目ID时：显示该项目的详细状态，包括工作目录、进程ID、错误日志等

### 重运行项目
```bash
annoeva rerun -p <project_id> [-a]
```
参数说明：
- `-p/--projectid`: 需要重运行的项目ID
- `-a/--all`: 从自动配置开始重新运行（可选标志）

功能说明：
- 重置项目状态
- 如果项目正在运行，会终止后台运行的work.sh进程和其子进程，但是不会对产生的qsub任务做处理
- 系统会自动检测到项目状态变化并重新启动work.sh
- 使用`-a`标志时，会重置自动配置状态，从autoconf阶段重新开始运行
- 适用于项目出错或配置修改后需要重新运行work.sh或autoconf的情况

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
- 删除项目的work.sh的后台任务和work.sh产生的子进程
- 对正run的项目的qsub任务不做处理

### 定时任务
```bash
annoeva cron -m <mode>
```
参数说明：
- `-m/--mode`: 定时任务模式
  - 1: 项目状态更新和自动执行（默认）
  - 2: 清理旧项目记录

功能说明：
- 模式1（-m 1）：
  - 定时更新数据库中的项目状态
  - 自动启动autoconfig配置程序
  - 自动执行work.sh分析脚本
  - 建议通过crontab定时执行（默认每18分钟一次）
  
- 模式2（-m 2）：
  - 清理一个月前已成功完成或失败的项目记录
  - 减少annoeva stat命令的输出量
  - 建议通过crontab每月1号执行

### 运行项目
```bash
annoeva run -p <project_id> -w <worksh_path>
```
参数说明：
- `-p/--projectid`: 项目ID
- `-w/--worksh`: work.sh文件路径

功能说明：
- 直接运行指定项目的分析脚本
- 执行work.sh脚本并记录执行状态
- 根据执行结果更新项目状态（完成/错误）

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

## 项目结构要求
每个项目目录必须包含以下子目录：
- `info/`: 存放客户信息表info.xlsx
- `Filter/`: 存放分析所需数据，数据整理齐全后需要有go.sign标志文件
- `Analysis/`: 分析结果输出目录

## 自动执行流程
1. 添加项目后，系统会持续监控项目目录
2. 当检测到info/info.xlsx和Filter/go.sign文件都存在时
3. 根据项目类型调用对应的autoconfig程序
4. 生成work.sh脚本并自动执行
5. 记录执行状态到数据库
6. 用户可通过stat命令查看项目状态

## 配置管理
系统会自动创建和管理以下配置文件：
- `~/.annoeva/annoeva.yaml`: 主配置文件
- `~/.annoeva/projects.db`: 项目数据库
- 自动配置路径映射表

## 定时任务设置建议
```bash
# 每18分钟更新项目状态
*/18 * * * * /path/to/annoeva cron -m 1

# 每月1号清理旧项目
0 0 1 * * /path/to/annoeva cron -m 2
```
