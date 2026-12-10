# autoconf — 自动配置

## 用法

```bash
annoeva autoconf -p <project_id> [--retry] [--force]
```

| 参数 | 说明 |
|---|---|
| `-p/--projectid` | 项目 ID |
| `--retry` | 内部标记：本次是 err 后的重试（抑制首次 err 告警） |
| `--force` | 允许在分析运行中重新生成配置（**危险**） |

!!! note "这是 worker 入口"
    正常由 cron 扫描派发（`autoconf_launch`），也可手动执行。重复执行由每项目 autoconf flock + 原子认领 + 所有权守卫三重防护。

## 逻辑判断

```mermaid
flowchart TD
    A["autoconf -p X"] --> B{"项目存在？autoconf=Y？"}
    B -->|不存在| B1["打印 not found，退出"]
    B -->|已 Y| B2["打印「已完成，无需执行」，退出"]
    B -->|其它| C{"pstat=run 且无 --force？"}
    C -->|是| C1["拒绝重新生成配置，退出"]
    C -->|否| D{"抢每项目 autoconf flock"}
    D -->|被占用| D1["「正在执行，本次退出」"]
    D -->|拿到| E{"autoconf 已是 running？<br/>（接管的陈旧认领）"}
    E -->|否| F["原子认领 N/err → running<br/>失败（状态已变更）则退出"]
    E -->|是| G
    F --> G["记录 conf_pid = 本进程"]
    G --> H{"本机有正在执行本项目 work.sh 的进程？"}
    H -->|有| H1["拒绝：判 err，不产生任何日志、不告警<br/>（等待不是新失败；旧 .e 是无关根因）"]
    H -->|无| I["轮转上次日志 autoconf_时间戳.o/.e<br/>每类最多保留 10 份"]
    I --> J["读取 ptype 对应 autoconf 程序配置"]
    J -->|配置坏/缺失| J1["原因写入 autoconf.sh.e，判 err"]
    J -->|OK| K["生成 autoconf.sh：<br/>autoconf程序 -in Analysis -t ptype<br/>&& annoeva decosh work.sh"]
    K --> L["bash autoconf.sh，stdout/stderr → .o/.e<br/>超时默认 600s（可配置）"]
    L -->|超时| L1["杀进程树，.e 追加超时说明，判 err"]
    L -->|结束| M{"autoconf.sh.sign 存在？"}
    M -->|是| N["autoconf = Y，清告警去重"]
    M -->|否| O["autoconf = err<br/>首次失败发告警，重试不重发"]
```

## 关键机制

### worker 化：慢配置不拖累扫描

cron 扫描**不同步执行** autoconf.sh，而是认领后 Popen 一个独立 worker（`start_new_session`，输出进 `wrapper.log`）。一个挂死的 autoconf 只影响它自己的项目，不会卡住整轮扫描和 cron 全局锁。完成由 `check_autoconf_stat` 检测：worker 活着 → 等；sign 在 → Y；宽限复检后仍无 → err。

### 失败无限重试，但可见

`autoconf=err` 的项目**每轮扫描（18 分钟）自动重试**。`stat -p` 会显示「持续失败中，最近尝试 N 分钟前」（按日志 mtime），重试不重复告警（首次 err 才发）。

### decosh 内置：手动执行也安全

autoconf.sh 的命令链末尾内置 `annoeva decosh <work.sh>`，因此**即使手动 `sh autoconf.sh`**，生成的 work.sh 也自带头尾包装（计时头、成功标记、sign 写入）。run 执行前还有一道幂等自愈，两道防线互为备份。

### 日志归档

每次尝试前把上一轮 `autoconf.sh.o/.e` 轮转为 `autoconf_<YYYYmmdd_HHMMSS>.o/.e`（不匹配清理 glob，得以幸存），每类上限 10 份——持续失败的无限重试不会撑爆磁盘。

### 拒绝路径零日志

「work.sh 正在执行，拒绝重新生成配置」的分支**不产生任何日志、不告警**：拒绝是一次等待，不是新失败；此时 `autoconf.sh.e` 里是上一次真实失败的根因，不能被覆盖或误发。这条拒绝消息只出现在 `wrapper.log`。
