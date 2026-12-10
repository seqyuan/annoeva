# addproject — 添加项目

## 用法

```bash
annoeva addproject -p <project_id> -t <pipeline_type> -d <workdir>
```

| 参数 | 说明 |
|---|---|
| `-p/--projectid` | 项目唯一标识，必填，如 `XS05KF23080-21` |
| `-t/--pipetype` | 产品类型，默认 `scrna`；决定调用哪个 autoconf 程序 |
| `-d/--workdir` | 项目工作目录，必须已存在且含 `info/` `Filter/` `Analysis/` 子目录 |

## 逻辑判断

```mermaid
flowchart TD
    A["addproject -p X -t T -d DIR"] --> B["workdir 规范化：<br/>expanduser + abspath"]
    B --> C{"目录存在？"}
    C -->|否| E1["打印「目录不存在」，不入库"]
    C -->|是| D{"realpath 与其它项目重复？<br/>（符号链接别名也算重复）"}
    D -->|是| E2["打印「该目录已由项目 Y 监控」，不入库"]
    D -->|否| F{"proid 已存在？<br/>（UNIQUE 约束）"}
    F -->|是| E3["打印「项目已存在，如需重跑请用 rerun」"]
    F -->|否| G["入库：dirstat/info/data/autoconf=N<br/>pstat='-'，run_num=0，user=当前用户"]
    G --> H["等待 cron 扫描：<br/>info.xlsx 与 GO.sign 就位后自动配置并启动"]
```

要点：

- **入库不触发任何执行**。addproject 只是登记；启动完全由 cron 扫描驱动。
- 同一 workdir 不允许两个 proid（realpath 比较 + UNIQUE 索引双保险）——两个项目跑同一个 Analysis 目录会互相破坏。
- 路径规范化在唯一 INSERT 入口完成，绕过 CLI 直接调 API 也进不了脏路径。

## 示例

```bash
annoeva addproject -p PM-XS01KF2025050345-54 -t scrna -d /data/projects/PM-XS01KF2025050345-54
```

!!! note "失败反馈"
    当前版本入库失败（目录不存在 / 重复）只打印提示，退出码仍为 0。脚本化调用时请检查输出或用 `annoeva stat -p <id>` 确认入库成功。
