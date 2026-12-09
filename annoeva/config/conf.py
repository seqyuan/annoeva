import socket
import re
from dataclasses import dataclass
from annoeva._utils import _get_yaml_data
import subprocess
import importlib.resources
from pathlib import Path
import os
import sys
from typing import Optional
from pathlib import Path
import yaml

from annoeva.db.database import SQLiteDB

DB_PATH = str(Path.home() / '.annoeva' / 'projects.db')  # 数据库路径常量
DB_DIR = os.path.expanduser(os.path.dirname(DB_PATH))

def personal_config():
    """Initialize personal configuration for annoeva.
    
    Creates the ~/.annoeva directory and initializes the projects database
    if they don't already exist.
    """
    
    os.makedirs(os.path.expanduser(DB_DIR), exist_ok=True)
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        tbj.crt_tb_sql()  # 确保每次初始化都尝试创建表
    finally:
        tbj.close_db()  # 确保连接被正确关闭
    
@dataclass
class cronlist(object):
    """Manage cron jobs for annoeva.
    
    Attributes:
        confpath (str): Path to configuration file
        confdir (str): Directory containing configuration file
        program (str): Path to annoeva executable
    
    Methods:
        add_cron(): Add cron jobs for periodic project monitoring and cleanup
    """
    confpath: str
    confdir: str = None
    program: str = None
    def __post_init__(self):
        self.confdir = os.path.dirname(self.confpath)
        if not os.path.exists(self.confdir):
            os.makedirs(self.confdir, exist_ok=True)
        if not os.path.exists(self.confpath):
            with open(self.confpath, 'w') as f:
                f.write(f'cronnode: {socket.gethostname()}\nwebhook:\n  url:\nautoconf:\n  scrna: /path/example/autoconf\n')
        else:
            conf = _get_yaml_data(self.confpath)
            if 'cronnode' not in conf:
                with open(self.confpath, 'a') as f:
                    f.write(f'cronnode: {socket.gethostname()}\nwebhook:\n  url:\nautoconf:\n  scrna: /path/example/autoconf\n')
            else:
                cronnode = conf["cronnode"]
                if cronnode != socket.gethostname():
                    sys.stderr.write(f"Please run annoeva on {cronnode}\nYou can change the default node by modified {self.confpath}\n")
                    sys.exit(1)

    def add_cron(self):
        """Register/upgrade the two annoeva crontab lines (B12/§2.3).

        Detection uses stable '# annoeva:cron:N' markers with in-place
        replacement; legacy unmarked 'annoeva cron -m N' lines are
        rewritten to the current command (free upgrade migration), so
        repeated `conf` never appends duplicates.
        """
        if not self.program:
            sys.stderr.write("未提供 annoeva 可执行入口，拒绝修改 crontab\n")
            return
        p = subprocess.Popen('crontab -l', shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdoutput, erroutput = p.communicate()
        crontable = str(stdoutput, 'utf-8').split('\n')

        marker1, marker2 = '# annoeva:cron:1', '# annoeva:cron:2'
        line1 = f'*/18 * * * * {self.program} cron -m 1   {marker1}'
        line2 = f'0 0 1 * * {self.program} cron -m 2   {marker2}'
        legacy1 = re.compile(r'(annoeva|annoeva\.scripts\.eva)\s+cron\s+-m\s+1\b')
        legacy2 = re.compile(r'(annoeva|annoeva\.scripts\.eva)\s+cron\s+-m\s+2\b')

        newtable = []
        found1 = found2 = changed = False
        for line in crontable:
            if marker1 in line:
                found1 = True
                changed = changed or line != line1
                newtable.append(line1)
            elif marker2 in line:
                found2 = True
                changed = changed or line != line2
                newtable.append(line2)
            elif legacy1.search(line):
                found1 = changed = True
                newtable.append(line1)
            elif legacy2.search(line):
                found2 = changed = True
                newtable.append(line2)
            else:
                newtable.append(line)
        if not found1:
            newtable.append(line1)
            changed = True
        if not found2:
            newtable.append(line2)
            changed = True
        if not changed:
            return

        pipe = os.popen('crontab', 'w')
        for line in newtable:
            if line == '':
                continue
            pipe.write(line + '\n')
        pipe.flush()
        pipe.close()

def get_autoconf_timeout(default: int = 600) -> int:
    """Read autoconf_timeout_seconds from user config; fallback to default.

    Never raises: a malformed config falls back to the module default.
    """
    try:
        user_config = os.path.expanduser(f'{DB_DIR}/annoeva.yaml')
        if os.path.isfile(user_config):
            conf = _get_yaml_data(user_config) or {}
            val = conf.get('autoconf_timeout_seconds')
            if isinstance(val, (int, float)) and val > 0:
                return int(val)
    except Exception:
        pass
    return default


def get_config_autoconf(ptype: str = 'scrna') -> Path:
    """Get autoconfiguration path for specified product type.
    
    Args:
        ptype (str): Product type identifier (default: 'scrna')
    
    Returns:
        Path: Path to auto configuration file
    
    The function checks for configuration in this order:
    1. User custom configuration (~/.annoeva/annoeva.yaml)
    2. Default package configuration (evaconf.yaml)
    """
    # 优先级1：用户自定义配置文件（如 ~/.annoeva/annoeva.yaml）
    user_config = os.path.expanduser(f'{DB_DIR}/annoeva.yaml')
    if os.path.isfile(user_config):
        conf = _get_yaml_data(user_config)
        if 'autoconf' in conf:
            if conf['autoconf'] is not None and ptype in conf['autoconf']:
                return conf['autoconf'][ptype]
    
    # 优先级2：包内默认配置文件
    try:
        print(importlib.resources.path("annoeva.config", "evaconf.yaml"),11111)
        with importlib.resources.path("annoeva.config", "evaconf.yaml") as default_config:
            conf = _get_yaml_data(default_config)
            if 'autoconf' in conf:
                if ptype in conf['autoconf']:
                    return conf['autoconf'][ptype]
    except FileNotFoundError:
        print("Default evaconf.yaml not found in package!")
        return None

def add_config_autoconf(autoconf_path: str, ptype: str = 'scrna') -> Path:
    """Add autoconfiguration path for specified product type.
    
    Args:
        autoconf_path (str): Path to auto configuration file
        ptype (str): Product type identifier (default: 'scrna')
    
    Add autoconf path to default package configuration (evaconf.yaml)
    """
    try:
        with importlib.resources.path("annoeva.config", "evaconf.yaml") as default_config:
            conf = _get_yaml_data(default_config)
            
            # 初始化autoconf节点如果不存在
            if 'autoconf' not in conf:
                conf['autoconf'] = {}
                
            # 更新配置
            conf['autoconf'][ptype] = autoconf_path
            
            # 保存修改后的配置
            with open(default_config, 'w', encoding='utf-8') as f:
                yaml.safe_dump(conf, f, allow_unicode=True, sort_keys=False)
            
            return Path(default_config)
            
    except PermissionError as e:
        print(f"权限不足无法修改配置文件: {e.filename}")
    except Exception as e:
        print(f"保存配置时发生错误: {str(e)}")
