使用说明
========

添加项目
--------

1. 使用以下命令添加新项目：

   .. code-block:: bash

      pycommander addproject -p <项目编号> -t <项目类型> -d <分析目录>

    例如：

2. 项目目录结构要求：

   - Analysis/：分析目录
   - info/：存放客户信息表info.xlsx
   - Filter/：存放分析数据，包含go.sign标志文件

3. 系统会自动监控项目目录，当检测到go.sign文件时，会根据项目类型调用对应的autoconfig程序。

查看项目状态
------------

使用以下命令查看所有项目状态：

.. code-block:: bash

   pycommander stat

查看单个项目详细信息：

.. code-block:: bash

   pycommander stat <项目编号>

重运行项目
----------

1. 使用以下命令重运行项目：

   .. code-block:: bash

      pycommander rerun <项目编号>

2. 功能说明：
   - 修改数据库中项目的状态
   - 如果项目正在运行，会终止后台运行的work.sh进程
   - 系统会自动检测到项目状态变化并重新启动work.sh
   - 适用于项目出错或配置修改后需要重新运行的情况

删除项目
--------

1. 使用以下命令删除项目：

   .. code-block:: bash

      pycommander delete <项目编号>

2. 功能说明：
   - 永久移除指定项目
   - 停止对该项目的所有监控
   - 从数据库中删除项目记录

定时任务
--------

1. 系统会自动配置crontab定时任务：
   - 首次运行pycommander时，会自动在用户的crontab中添加定时任务
   - 默认配置为每18分钟执行一次模式1（-m 1）
   - 每月1号执行一次模式2（-m 2）

2. 用户自定义定时任务：
   - 可以通过编辑crontab自定义执行周期
   - 使用以下命令编辑crontab：

     .. code-block:: bash

        crontab -e

   - 查找并修改以下行来调整执行周期：

     .. code-block:: bash

        */18 * * * * pycommander cron -m 1
        0 0 1 * * pycommander cron -m 2

3. 手动执行定时任务：

   .. code-block:: bash

      pycommander cron -m <模式>

4. 模式说明：
   - 模式1（-m 1）：
     - 更新数据库中的项目状态
     - 自动启动autoconfig配置程序
     - 自动执行work.sh分析脚本
   - 模式2（-m 2）：
     - 清理一个月前已成功完成的项目记录
     - 减少commander stat命令的输出量
