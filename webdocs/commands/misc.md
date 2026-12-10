# 辅助命令

## pautoconf — 添加自动配置路径

```bash
annoeva pautoconf -a /path/to/autoconf_program -t scrna
```

为指定产品类型向 `~/.annoeva/annoeva.yaml` 的 `autoconf` 映射添加路径，成功后打印配置。等价于手工编辑 YAML，但避免格式错误。复合命令（带参数）用引号包裹。

## conf — 查看配置并初始化

```bash
annoeva conf
```

打印生效配置路径与包内默认配置路径；初始化 `~/.annoeva/` 与数据库；合并 YAML 默认键；注册/升级 crontab。详见[安装与初始化](../install.md)。

## decosh — 包装 work.sh（幂等）

```bash
annoeva decosh /path/to/Analysis/work.sh
```

给 work.sh 加上标准头尾包装：

```bash
#!/bin/bash
echo ==========start at : `date ...` ==========
<原内容> && \
echo ==========end at : `date ...` ========== && \
echo Live_long_and_prosper 1>&2 && \
echo Live_long_and_prosper > work.sh.sign
sleep 10s
```

- **幂等**：已含成功标记的脚本原样通过，不重复包装、不删产物。
- 已内置于 autoconf.sh 命令链末尾，手动执行 autoconf 也安全；run 执行前还有一道自愈。一般无需手动调用。
- 判定约定：**整条 `&&` 链全部成功才写 sign**——sign 存在即本轮成功。

## doctor — 体检可疑 workdir

```bash
annoeva doctor
```

列出两类可疑记录，**只提示、绝不自动迁移**：

| 类型 | 提示 |
|---|---|
| 相对路径 workdir | 给出基于**当前目录**的建议绝对路径（入库时的 cwd 已丢失，需人工确认基准） |
| 目录不存在 | 列出 proid 与路径 |

历史遗留数据（B1 之前入库的相对路径）用此命令排查；确认后人工修正 DB 或重新登记。

## version — 版本信息

```bash
annoeva --version
annoeva version
```

从已安装包的元数据读取版本；未安装（源码直跑）时显示 unknown。
