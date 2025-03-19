使用说明
========

添加项目
--------

1. 使用以下命令添加新项目：

   .. code-block:: bash

      pycommander add-project <项目编号> <项目类型> <分析目录>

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
