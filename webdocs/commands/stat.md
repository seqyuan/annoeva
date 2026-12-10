# stat — 状态查询

## 用法

```bash
annoeva stat            # 汇总视图（默认过滤）
annoeva stat -a         # 全部项目，不过滤
annoeva stat -p <id>    # 单项目详情 + 错误日志尾部
```

## 汇总视图的逻辑判断

```mermaid
flowchart TD
    A["annoeva stat"] --> B["打印扫描心跳摘要：<br/>最后扫描 N 分钟前 | 项目数 | 耗时 | errors"]
    B --> C{"心跳超过 3×18 分钟？"}
    C -->|是| C1["红色警告：cron 已 N 分钟未成功扫描"]
    C -->|否| D
    C1 --> D["读取全部项目"]
    D --> E["默认过滤：etime 为空 或 最近两周内"]
    E --> F{"过滤后仍 >30 行？"}
    F -->|是| G["隐藏 info='N' 的项目<br/>并打印「已隐藏 N 个，stat -a 查看全部」"]
    F -->|否| H
    G --> H["定宽表格输出<br/>err 粉红 / done 淡蓝"]
```

列：`proid(40) ptype dirstat info data autoconf stime etime pstat`。

- **proid 列宽 40**：真实项目编号（批次后缀+样本区间）不再被截断——这是你要复制到其它命令里的字符串。
- 两周过滤用 `pd.DateOffset`（不是 Timedelta，规避 numpy≥2.5 弃用）。
- 心跳里的 `errors: N` 表示上一轮扫描有 N 个项目处理异常（红色显示）——「看起来很快的绿色扫描」可能每个项目都在抛异常。

## 单项目详情（`-p`）

显示：`proid ptype / workdir/Analysis / pstat / autoconf / pid / conf_pid / work.sh stderr 路径`，然后按状态附加日志：

| 状态 | 附加输出 |
|---|---|
| `pstat=err` | `work.sh.e` 末尾 5 行（最多读最后 16KB，GB 级日志不会 OOM） |
| `autoconf=err` | 「持续失败中，每 18 分钟自动重试，最近尝试 N 分钟前」（按日志 mtime 计算）+ `autoconf.sh.e` 末尾 |
| 其它 | 仅状态行 |

`conf_pid` 为 NULL/0 的历史行显示 `-` 而不是 `None`。

## 使用建议

```bash
# 值班日常第一眼：心跳是否正常 + 有没有 err
annoeva stat

# 排查某个 err 项目：先看详情和日志尾部
annoeva stat -p PM-XS01KF2025050345-54

# 找很久以前完成的项目（默认视图看不到）
annoeva stat -a
```

!!! warning "stat 是只读的"
    stat 不改变任何状态。看到 err 先按[故障排查](../troubleshooting.md)核实流程是否真的停了，再决定 rerun / 交接班。
