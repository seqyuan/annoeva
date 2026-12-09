"""Utility functions for Annoeva package.

This module provides various helper functions for shell script generation,
YAML file handling, and terminal output formatting.
"""

# Standard library imports
import glob
import os
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any, Dict
import psutil
import os
import signal
import time
# Third-party imports
import yaml
from colorama import Back, Fore, Style

def generate_shell(shell: str, content: str, finish_string: str = "Live_long_and_prosper") -> None:
    """Generate a shell script with standardized formatting and logging.
    
    Args:
        shell: Path to the shell script to be created
        content: The main command content to be executed
        finish_string: Completion message to be logged (default: "Live_long_and_prosper")
    
    Returns:
        None: Creates a shell script file at the specified path
        
    Example:
        >>> generate_shell("run_pipeline.sh", "python main.py", "Pipeline completed")
    """
    shell = str(shell)
    print(shell, content)
    
    # Clean up any existing related files
    for file in glob.glob(shell + '.*'):
        os.remove(file)
        
    # Write new shell script
    with open(shell, 'w') as f:
        f.write('#!/bin/bash\n')
        f.write('echo ==========start at : `date -d today +"%Y-%m-%d %H:%M:%S"` ==========\n')
        f.write(content + ' && ' + '\\\n')
        f.write('echo -e \"\\n\"==========end at : `date -d today +"%Y-%m-%d %H:%M:%S"` ========== && \\\n')
        f.write('echo -e \"\\n\"' + finish_string + ' 1>&2 && \\\n')
        f.write('echo ' + finish_string + ' > ' + shlex.quote(shell + '.sign') + '\n')
        f.write('sleep 10s')

def decorate_shell(shell: str, finish_string: str = "Live_long_and_prosper") -> None:
    """Add standardized formatting and logging to an existing shell script.
    
    Args:
        shell: Path to the existing shell script to be decorated
        finish_string: Completion message to be logged (default: "Live_long_and_prosper")
    
    Returns:
        None: Modifies the shell script file at the specified path
        
    Example:
        >>> decorate_shell("run_pipeline.sh", "Pipeline completed")
    """
    shell = str(shell)

    # Read existing script content first; idempotency guard: an already
    # decorated script passes through untouched (no double wrapping, no
    # artifact deletion). This also makes it safe to call decorate_shell
    # as a self-heal step before every execution.
    try:
        with open(shell, encoding='utf-8', errors='replace') as f:
            content = f.read().rstrip()
    except OSError:
        return
    if finish_string in content:
        return

    # Clean up any existing related files
    for file in glob.glob(shell + '.*'):
        os.remove(file)

    # Write decorated shell script
    with open(shell, 'w') as f:
        f.write('#!/bin/bash\n')
        f.write('echo ==========start at : `date -d today +"%Y-%m-%d %H:%M:%S"` ==========\n')
        f.write(content + ' && ' + '\\\n')
        f.write('echo -e \"\\n\"==========end at : `date -d today +"%Y-%m-%d %H:%M:%S"` ========== && \\\n')
        f.write('echo -e \"\\n\"' + finish_string + ' 1>&2 && \\\n')
        f.write('echo ' + finish_string + ' > ' + shlex.quote(shell + '.sign') + '\n')
        f.write('sleep 10s')


def _get_yaml_data(yaml_file: str) -> Dict[str, Any]:
    """Load and parse YAML configuration file.
    
    Args:
        yaml_file: Path to the YAML configuration file
        
    Returns:
        Dict[str, Any]: Parsed YAML data as dictionary
        
    Raises:
        yaml.YAMLError: If the YAML file is malformed
        FileNotFoundError: If the specified file does not exist
        
    Example:
        >>> config = _get_yaml_data("config.yaml")
    """
    with open(yaml_file, "r", encoding="utf-8") as file:
        file_data = file.read()
        return yaml.safe_load(file_data)

# 定义颜色和格式
ERR_COLOR = Fore.RED  # 错误标记为红色
RESET = Style.RESET_ALL

# 处理数据和颜色
def format_cell(cell: Any) -> str:
    """Format cell content with error highlighting.
    
    Args:
        cell: The content to be formatted (can be any type)
        
    Returns:
        str: Formatted string with error highlighting if applicable
        
    Example:
        >>> format_cell("error: file not found")
        '\x1b[31merror: file not found\x1b[0m'
    """
    cell_str = str(cell)
    if 'error' in cell_str:
        return f"{ERR_COLOR}{cell_str}{RESET}"
    return cell_str

def yes_green_err_red(astring: str, gg: str, rr: str, yy: str) -> str:
    """Apply color formatting to string based on match conditions.
    
    Args:
        astring: The string to be formatted
        gg: Match value for green background
        rr: Match value for red background  
        yy: Match value for yellow background
        
    Returns:
        str: Formatted string with background color if matched
        
    Example:
        >>> yes_green_err_red("success", "success", "error", "warning")
        '\x1b[42msuccess\x1b[0m'
    """
    if astring == gg:
        return f'{Back.GREEN}{astring}{Style.RESET_ALL}'
    elif astring == rr:
        return f'{Back.RED}{astring}{Style.RESET_ALL}'
    elif astring == yy:
        return f'{Back.YELLOW}{astring}{Style.RESET_ALL}'
    return astring

def same_len(strings: Any, lens: int) -> str:
    """Pad or truncate string to specified length.
    
    Args:
        strings: The input to be processed (will be converted to string)
        lens: The desired length of the output string
        
    Returns:
        str: String of exact length, padded with spaces or truncated
        
    Example:
        >>> same_len("hello", 8)
        'hello   '
        >>> same_len("hello world", 5)
        'hello'
    """
    strings = str(strings)
    if len(strings) <= lens:
        return strings + ' ' * (lens - len(strings))
    return strings[:lens]

def get_annoeva_argv() -> list:
    """argv for invoking annoeva from the CURRENT interpreter (B12).

    Preferred: [sys.executable, '-m', 'annoeva.scripts.eva'] — binds the
    running interpreter, immune to conda/venv/pipx layout guessing and
    PATH picking the wrong environment. Fallback: absolute console
    script found via which(). Raises instead of returning a placeholder
    string that would be executed as a command.
    """
    if sys.executable:
        return [sys.executable, '-m', 'annoeva.scripts.eva']
    found = shutil.which('annoeva')
    if found:
        return [found]
    raise RuntimeError("无法定位 annoeva 可执行入口（sys.executable 与 PATH 均不可用）")


def get_annoeva_cron_cmd() -> str:
    """Shell command string for crontab lines (B12/§2.3).

    Preferred: absolute console script path (stable across interpreter
    changes); fallback: shlex-joined '-m' invocation (sys.executable may
    contain spaces). Raises on total failure so callers refuse to write
    a broken crontab.
    """
    found = shutil.which('annoeva')
    if found:
        return shlex.quote(found)
    if sys.executable:
        return shlex.join([sys.executable, '-m', 'annoeva.scripts.eva'])
    raise RuntimeError("无法定位 annoeva 可执行入口，拒绝写入 crontab")

def cmdline_matches_worksh(cmdline, worksh: str, proc=None) -> bool:
    """Identity check: does this cmdline belong to a process running worksh?

    Three-level match (B6, replaces the dangerous substring check that
    matched `tail -f work.sh.e` / `vim work.sh` and could kill innocent
    processes):
      L1: exact argv token equality (zero syscalls)
      L2: basename prefilter to keep L3 cheap on full process scans
      L3: realpath normalization; relative args resolved against the
          process cwd (symlinks / `cd Analysis && sh work.sh` invocations).
          Any cwd/realpath failure is conservatively False.

    Known edge (N4): `--worksh=/path/work.sh` equals-form tokens pass L2
    but fail L3; the wrapper always uses the space form.

    Args:
        cmdline: argv list of the process
        worksh: work.sh path recorded for the project
        proc: optional psutil.Process for cwd resolution in L3
    """
    if not worksh or not cmdline:
        return False
    worksh_abs = os.path.abspath(worksh)
    # L1: exact token equality
    for arg in cmdline:
        if arg == worksh or arg == worksh_abs:
            return True
    # L2 + L3
    base = os.path.basename(worksh_abs)
    target_real = os.path.realpath(worksh_abs)
    cwd = None
    for arg in cmdline:
        if not arg or os.path.basename(arg) != base:
            continue
        path = arg
        if not os.path.isabs(arg):
            if proc is None:
                continue
            if cwd is None:
                try:
                    cwd = proc.cwd()
                except (psutil.AccessDenied, psutil.NoSuchProcess,
                        psutil.ZombieProcess, OSError):
                    return False
            path = os.path.join(cwd, arg)
        try:
            if os.path.realpath(path) == target_real:
                return True
        except OSError:
            continue
    return False


def cmdline_matches_autoconf(cmdline, proid) -> bool:
    """Identity check for an autoconf worker process (batch 4).

    Worker argv contains 'autoconf' plus the adjacent pair ('-p', proid).
    Token-level, same philosophy as cmdline_matches_worksh.
    """
    if not cmdline or not proid:
        return False
    if 'autoconf' not in cmdline:
        return False
    proid = str(proid)
    for i in range(len(cmdline) - 1):
        if cmdline[i] == '-p' and cmdline[i + 1] == proid:
            return True
    return False


def resolve_worksh_pid(pid, worksh: str) -> int:
    """Return the identity-verified pid running worksh, or 0.

    Checks the recorded pid first (refuses reused pids), then scans the
    process table. AccessDenied on the recorded pid refuses (returns 0
    with a message) rather than risking an unrelated kill.
    """
    target = None
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        pid = 0
    if pid:
        try:
            proc = psutil.Process(pid)
            if cmdline_matches_worksh(proc.cmdline(), worksh, proc):
                target = pid
            else:
                print(f"pid {pid} 已被其他进程复用，跳过直接 kill")
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            print(f"无法验证 pid {pid} 身份，拒绝 kill")
            return 0

    if target is None:
        for proc in psutil.process_iter(['pid', 'cmdline']):
            try:
                cmdline = proc.info.get('cmdline') or []
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if cmdline_matches_worksh(cmdline, worksh, proc):
                target = proc.info['pid']
                break
    return target or 0


def kill_worksh_tree(pid, worksh: str, sig=signal.SIGTERM) -> bool:
    """Kill a project's process tree only after verifying its identity.

    Guards against PID reuse: the recorded pid is killed only if its
    cmdline still references this project's work.sh. Otherwise scans for
    the real running process; if none is found, nothing is killed.

    B8/§2.1: for SESSION LEADERS (pgid == pid, i.e. launched with
    start_new_session=True) kill the whole process group — catches
    double-forked descendants the psutil tree walk misses. Non-leaders
    (legacy wrappers) MUST fall back to the tree walk: their pgid belongs
    to the spawning cron/CLI group and killpg would hit innocent
    processes. Identity is re-verified right before signaling (TOCTOU).

    Args:
        pid: Recorded process id (may be stale/reused; 0/None allowed)
        worksh (str): Absolute path of the project's work.sh
        sig: Signal to send (default: SIGTERM)

    Returns:
        bool: True if a matching process tree was killed, False otherwise
    """
    if not worksh:
        print("worksh 路径为空，无法验证进程身份，拒绝 kill")
        return False
    target = resolve_worksh_pid(pid, worksh)
    if not target:
        print(f"未找到 {worksh} 对应的运行进程")
        return False

    try:
        proc = psutil.Process(target)
        create_time = proc.create_time()
        pgid = os.getpgid(target)
    except (psutil.NoSuchProcess, ProcessLookupError):
        return True  # already gone
    except (psutil.AccessDenied, PermissionError):
        return kill_process_tree(target, sig=sig)

    if pgid != target:
        # NOT a session leader: killpg would signal an unrelated group.
        return kill_process_tree(target, sig=sig)

    # Session leader: re-verify identity, then kill the group.
    try:
        proc = psutil.Process(target)
        if (proc.create_time() != create_time
                or not cmdline_matches_worksh(proc.cmdline(), worksh, proc)):
            print("kill 前二次校验失败，进程身份已变化，拒杀")
            return False
        os.killpg(pgid, sig)
    except (psutil.NoSuchProcess, ProcessLookupError):
        return True
    except (psutil.AccessDenied, PermissionError):
        return kill_process_tree(target, sig=sig)
    deadline = time.time() + 2
    while time.time() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return True


def kill_process_tree(pid, sig=signal.SIGTERM):
    """Kill a process tree including all its children.
    
    Args:
        pid: Process ID to kill
        sig: Signal to send (default: SIGTERM)
    
    Returns:
        bool: True if successful, False otherwise
    """
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        print(f"进程 {pid} 不存在")
        return False

    try:
        # 获取进程信息用于日志（安全地处理args属性）
        try:
            # parent_name = parent.name()
            parent_cmd = ' '.join(parent.cmdline()) if parent.cmdline() else f"PID {pid}"
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            parent_cmd = f"PID {pid}"
        
        print(f"正在终止进程树: {parent_cmd}")
        
        # 获取所有子进程（包括孙进程等）
        children = parent.children(recursive=True)
        
        # 先终止所有子进程
        for child in children:
            try:
                child_name = child.name()
                child_cmd = ' '.join(child.cmdline()) if child.cmdline() else f"PID {child.pid}"
                child.send_signal(sig)
                print(f"已发送信号 {sig} 到子进程: {child_cmd}")
            except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
                print(f"无法终止子进程: {e}")
        
        # 等待子进程退出
        if children:
            print("等待子进程退出...")
            for child in children:
                try:
                    child.wait(timeout=2)  # 等待最多5秒
                except (psutil.TimeoutExpired, psutil.NoSuchProcess):
                    # 如果超时，强制杀死
                    try:
                        child.kill()
                        print(f"强制杀死子进程 PID {child.pid}")
                    except psutil.NoSuchProcess:
                        pass
        
        # 最后终止父进程
        parent.send_signal(sig)
        print(f"已发送信号 {sig} 到父进程: {parent_cmd}")
        
        # 等待父进程退出
        try:
            parent.wait(timeout=2)
            print(f"进程树已成功终止")
            return True
        except psutil.TimeoutExpired:
            # 如果超时，强制杀死父进程
            try:
                parent.kill()
                print(f"强制杀死父进程 PID {pid}")
                return True
            except psutil.NoSuchProcess:
                print(f"父进程已退出")
                return True
                
    except psutil.NoSuchProcess:
        print(f"进程 {pid} 在操作过程中已退出")
        return True
    except Exception as e:
        print(f"终止进程树时发生错误: {e}")
        return False
    

