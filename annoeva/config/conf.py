import socket
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from annoeva._utils import _get_yaml_data
import importlib.resources
from pathlib import Path
import os
import sys
from typing import Optional
from pathlib import Path
import yaml

from annoeva.db.database import SQLiteDB
from annoeva.paths import DB_PATH, DB_DIR, CONF_PATH, SCAN_INTERVAL_SECONDS, ANNOEVA_HOME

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
        # C8: NEVER text-append to YAML — duplicate keys make the appended
        # defaults silently overwrite the user's webhook/autoconf values.
        # Always load -> merge missing keys -> atomic dump.
        conf = {}
        if os.path.exists(self.confpath):
            conf = _get_yaml_data(self.confpath) or {}
            cronnode = conf.get('cronnode')
            if cronnode and str(cronnode).split('.')[0].casefold() != \
                    socket.gethostname().split('.')[0].casefold():
                sys.stderr.write(f"Please run annoeva on {cronnode}\nYou can change the default node by modified {self.confpath}\n")
                sys.exit(1)
        changed = not os.path.exists(self.confpath)
        if 'cronnode' not in conf:
            conf['cronnode'] = socket.gethostname()
            changed = True
        if 'webhook' not in conf:
            conf['webhook'] = {'url': None}
            changed = True
        if 'autoconf' not in conf:
            conf['autoconf'] = {'scrna': '/path/example/autoconf'}
            changed = True
        if changed:
            tmp = self.confpath + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                yaml.safe_dump(conf, f, allow_unicode=True, sort_keys=False)
            os.replace(tmp, self.confpath)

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
        # E6: */N needs 1 <= N <= 59 — an out-of-range minute step makes
        # the crontab line silently invalid.
        interval_min = SCAN_INTERVAL_SECONDS // 60
        if not 1 <= interval_min <= 59:
            sys.stderr.write(f"SCAN_INTERVAL_SECONDS={SCAN_INTERVAL_SECONDS} 非法（分钟步长需在 1..59），拒绝修改 crontab\n")
            return
        # E4: missing crontab binary must be a readable error, not a
        # FileNotFoundError traceback (shell=True used to mask it as 127).
        # E7: LC_ALL=C pins the 'no crontab' message language.
        try:
            p = subprocess.Popen(['crontab', '-l'], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE,
                                 env=dict(os.environ, LC_ALL='C'))
        except FileNotFoundError:
            sys.stderr.write("未找到 crontab 命令，无法注册定时任务\n")
            return
        stdoutput, erroutput = p.communicate()
        # D2: a failed READ must never be treated as an empty table —
        # installing our two lines would wipe all of the user's other
        # jobs, and the backup would be empty (unrecoverable).
        if p.returncode != 0 and b'no crontab' not in erroutput.lower():
            sys.stderr.write("读取现有 crontab 失败，已中止且未做任何修改: "
                             f"{erroutput.decode(errors='replace')[:200]}\n")
            return
        crontable = str(stdoutput, 'utf-8').split('\n')

        marker1, marker2 = '# annoeva:cron:1', '# annoeva:cron:2'
        # C10: pin ANNOEVA_HOME into the crontab when it is overridden —
        # cron's bare environment would otherwise read a different DB.
        env_prefix = ''
        if os.environ.get('ANNOEVA_HOME'):
            # D12: the normalized absolute value, never the raw env string
            env_prefix = f'env ANNOEVA_HOME={shlex.quote(ANNOEVA_HOME)} '
        line1 = f'*/{interval_min} * * * * {env_prefix}{self.program} cron -m 1   {marker1}'
        # C2: 00:00 collides with */18 (which fires at :00) every month;
        # 03:07 never collides, so the monthly cleanup actually runs.
        line2 = f'7 3 1 * * {env_prefix}{self.program} cron -m 2   {marker2}'
        legacy1 = re.compile(r'(annoeva|annoeva\.scripts\.eva)\s+cron\s+-m\s+1\b')
        legacy2 = re.compile(r'(annoeva|annoeva\.scripts\.eva)\s+cron\s+-m\s+2\b')

        newtable = []
        found1 = found2 = changed = False
        for line in crontable:
            # D10: append only the FIRST occurrence — a marker line and a
            # legacy line coexisting must not produce two identical rows
            # (two processes every tick -> lock contention -> noise).
            if marker1 in line:
                changed = changed or line != line1 or found1
                if not found1:
                    found1 = True
                    newtable.append(line1)
            elif marker2 in line:
                changed = changed or line != line2 or found2
                if not found2:
                    found2 = True
                    newtable.append(line2)
            elif legacy1.search(line):
                changed = True
                if not found1:
                    found1 = True
                    newtable.append(line1)
            elif legacy2.search(line):
                changed = True
                if not found2:
                    found2 = True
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

        # C7: backup first; install the FULL table in one shot and check
        # the exit code — this is the only code that can destroy the
        # user's global crontab, it must never claim success blindly.
        backup = None
        try:
            os.makedirs(DB_DIR, exist_ok=True)
            backup = os.path.join(DB_DIR, f'crontab.bak.{int(time.time())}')
            with open(backup, 'w', encoding='utf-8') as f:
                f.write(str(stdoutput, 'utf-8'))
        except OSError:
            backup = None
        table = '\n'.join(line for line in newtable if line != '') + '\n'
        r = subprocess.run(['crontab', '-'], input=table.encode('utf-8'),
                           capture_output=True)
        if r.returncode != 0:
            sys.stderr.write(f"crontab 写入失败 (exit {r.returncode}): "
                             f"{r.stderr.decode(errors='replace')[:200]}\n")
            if backup:
                sys.stderr.write(f"原 crontab 已备份: {backup}\n")

def get_kill_hook(ptype: str = 'scrna'):
    """Per-ptype scheduler-side kill hook (B8), e.g. a qdel wrapper.

    Configured as kill_hook: {scrna: /path/hook.sh} in annoeva.yaml.
    Never raises; absent config means no hook.
    """
    try:
        if os.path.isfile(CONF_PATH):
            conf = _get_yaml_data(CONF_PATH) or {}
            hooks = conf.get('kill_hook') or {}
            if isinstance(hooks, dict):
                return hooks.get(ptype)
    except Exception:
        pass
    return None


def run_kill_hook(ptype: str, proid: str, workdir: str, pid) -> None:
    """Invoke the kill hook BEFORE the local kill (B8/D6/E2).

    Hook argv: <hook...> <proid> <workdir> <pid-hint>. The hook's real
    contract is (proid, workdir); the pid hint may be an EMPTY STRING
    when no local process exists — never '0': `kill 0` signals the
    caller's entire process group (E2). Hooks must treat an empty pid
    as 'locate jobs by proid/workdir'.
    The hook runs in its OWN session so even a rogue `kill 0` inside it
    cannot reach annoeva's group. Failure: warn and continue.
    """
    hook = get_kill_hook(ptype)
    if not hook:
        return
    try:
        argv = shlex.split(str(hook)) + [str(proid), str(workdir), str(pid)]
        r = subprocess.run(argv, timeout=60, capture_output=True,
                           start_new_session=True)
        if r.returncode != 0:
            err = r.stderr.decode(errors='replace')[:200]
            print(f"kill_hook 退出码 {r.returncode}（警告，继续本地 kill）: {err}")
    except Exception as e:
        print(f"kill_hook 执行失败（警告，继续本地 kill）: {e}")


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
    # C26: a broken YAML / non-string value must surface as a READABLE
    # error (the caller writes it to autoconf.sh.e), not a bare traceback
    # buried in wrapper.log.
    user_config = os.path.expanduser(f'{DB_DIR}/annoeva.yaml')
    if os.path.isfile(user_config):
        try:
            conf = _get_yaml_data(user_config) or {}
        except yaml.YAMLError as e:
            raise ValueError(f"配置文件损坏 {user_config}: {e}")
        section = conf.get('autoconf')
        if isinstance(section, dict) and ptype in section:
            val = section[ptype]
            if val is not None and not isinstance(val, str):
                raise ValueError(f"autoconf.{ptype} 配置值非法（应为路径字符串）: {val!r}")
            if val:
                return val
    
    # 优先级2：包内默认配置文件
    try:
        with importlib.resources.path("annoeva.config", "evaconf.yaml") as default_config:
            conf = _get_yaml_data(default_config)
            if 'autoconf' in conf:
                if ptype in conf['autoconf']:
                    return conf['autoconf'][ptype]
    except FileNotFoundError:
        print("Default evaconf.yaml not found in package!")
        return None

def add_config_autoconf(autoconf_path: str, ptype: str = 'scrna') -> Path:
    """Add autoconfiguration path for specified product type (B4a).

    Writes the USER-level ~/.annoeva/annoeva.yaml (read side already
    prefers it): survives package upgrades/reinstalls, needs no
    site-packages write permission, no cross-user clobbering. The
    packaged evaconf.yaml is a read-only default.
    
    Args:
        autoconf_path (str): Path to auto configuration file
        ptype (str): Product type identifier (default: 'scrna')
    """
    os.makedirs(DB_DIR, exist_ok=True)
    conf = {}
    if os.path.isfile(CONF_PATH):
        conf = _get_yaml_data(CONF_PATH) or {}
    if not isinstance(conf.get('autoconf'), dict):
        conf['autoconf'] = {}
    conf['autoconf'][ptype] = autoconf_path
    # Atomic write (mirrors cronlist): a crash mid-dump must never leave
    # the user's config truncated — the old direct open('w') could.
    tmp = CONF_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        yaml.safe_dump(conf, f, allow_unicode=True, sort_keys=False)
    os.replace(tmp, CONF_PATH)
    return Path(CONF_PATH)
