# v3-final 开工前实施注记（原作者复核批准）

- 日期：2026-12-09
- 结论：**批准 `code-review-v1.3.0-v3-final.md` 作为唯一实施基线**。R1–R6 裁定与三处补强均经独立复核（§2.1 组 leader 主张已本机实测：非 leader 子进程 pgid == 调用者组，killpg 无校验即自伤）。
- 以下 4 注记不阻塞开工，落地时执行：

| # | 位置 | 注记 |
|---|---|---|
| N1 | B3 心跳 | "每处理完一个项目刷新"存在差一错误：停摆时心跳指向最后*完成*的项目，告警指错对象。改为**每个阶段开始时**写 `{ts, proid, phase}`，卡死时文件内容即案发现场 |
| N2 | B9 锁文件名 | proid 为用户输入，可能含 `/`，`locks/<proid>.lock` 有路径穿越。sanitize（`re.sub(r'[^\w.-]', '_', proid)`）或可读前缀+哈希 |
| N3 | B1 重复 workdir | 查重在 abspath 之上再过 `realpath`，软链接别名指向同一目录时不漏 |
| N4 | B6 L2 预筛 | click `--worksh=/path/work.sh` 等号形式 token 过 L2 但 L3 失配。wrapper 恒用空格形式，记录为已知边界即可 |

措辞修正（不影响结论）：§2.1 "killpg 杀掉 cron 本身"——spawn 旧 wrapper 的 cron tick 早已退出，实际受害者是**同组存活的其他项目 wrapper**（同轮扫描的兄弟 pipeline）或发起 rerun 的 CLI 自身。危险性不变，更隐蔽。

批次与版本规划（1.3.1 / 1.4.0 / 2.0.0）无异议。第一批执行顺序：B13 → B1 → B6 ∥ B3 ∥ B14。
