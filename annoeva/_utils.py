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
from typing import Any, Dict
import psutil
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
    if sys.stdout.isatty():  # C21: no cron mail storm from routine prints
        print(shell, content)

    # C1: atomic write — a running `sh` keeps the OLD inode; in-place
    # truncation would make it interpret the new file at stale offsets.
    # C17: explicit utf-8 (GBK locales would crash/mojibake).
    tmp = f'{shell}.tmp.{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('#!/bin/bash\n')
        f.write('echo ==========start at : `date -d today +"%Y-%m-%d %H:%M:%S"` ==========\n')
        f.write(content + ' && ' + '\\\n')
        f.write('echo -e \"\\n\"==========end at : `date -d today +"%Y-%m-%d %H:%M:%S"` ========== && \\\n')
        f.write('echo -e \"\\n\"' + finish_string + ' 1>&2 && \\\n')
        f.write('echo ' + finish_string + ' > ' + shlex.quote(shell + '.sign') + '\n')
        f.write('sleep 10s')
    os.replace(tmp, shell)

    # Clean up stale artifacts AFTER the replace (a failed write must not
    # leave the project without a script).
    for file in glob.glob(shell + '.*'):
        if '.tmp.' in os.path.basename(file):
            continue  # never delete a concurrent writer's temp file
        try:
            os.remove(file)
        except OSError:
            pass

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

    # C1/C17: atomic replace + explicit utf-8 (see generate_shell).
    tmp = f'{shell}.tmp.{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('#!/bin/bash\n')
        f.write('echo ==========start at : `date -d today +"%Y-%m-%d %H:%M:%S"` ==========\n')
        f.write(content + ' && ' + '\\\n')
        f.write('echo -e \"\\n\"==========end at : `date -d today +"%Y-%m-%d %H:%M:%S"` ========== && \\\n')
        f.write('echo -e \"\\n\"' + finish_string + ' 1>&2 && \\\n')
        f.write('echo ' + finish_string + ' > ' + shlex.quote(shell + '.sign') + '\n')
        f.write('sleep 10s')
    os.replace(tmp, shell)

    for file in glob.glob(shell + '.*'):
        if '.tmp.' in os.path.basename(file):
            continue
        try:
            os.remove(file)
        except OSError:
            pass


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

def _annoeva_subcmd(cmdline):
    """D5: anchor the annoeva entry at the FRONT of argv, return subcommand.

    Real shapes (shebang scripts put the INTERPRETER at argv[0]):
      ['annoeva', 'run', ...]                          -> 'run'
      [python, '/prefix/bin/annoeva', 'run', ...]      -> 'run'
      [sh, '/path/annoeva', 'autoconf', ...]           -> 'autoconf'
      [python3.11, '-m', 'annoeva.scripts.eva', 'run', ...] -> 'run'
    grep/editor merely MENTIONING the tokens later in argv -> None.
    """
    if not cmdline or not cmdline[0]:
        return None
    head = os.path.basename(cmdline[0])
    if head == 'annoeva' and len(cmdline) > 1:
        return cmdline[1]
    if (len(cmdline) > 2
            and (head.startswith('python') or head in ('sh', 'bash', 'dash'))
            and os.path.basename(cmdline[1]) == 'annoeva'):
        return cmdline[2]
    if (len(cmdline) > 3 and head.startswith('python')
            and cmdline[1] == '-m' and cmdline[2] == 'annoeva.scripts.eva'):
        return cmdline[3]
    return None


def _arg_path_matches(arg, worksh, worksh_abs, target_real, proc) -> bool:
    """L1 token equality, then L2 basename prefilter + L3 realpath/cwd."""
    if arg == worksh or arg == worksh_abs:
        return True
    if not arg or os.path.basename(arg) != os.path.basename(worksh_abs):
        return False
    path = arg
    if not os.path.isabs(arg):
        if proc is None:
            return False
        try:
            path = os.path.join(proc.cwd(), arg)
        except (psutil.AccessDenied, psutil.NoSuchProcess,
                psutil.ZombieProcess, OSError):
            return False
    try:
        return os.path.realpath(path) == target_real
    except OSError:
        return False


def cmdline_matches_worksh(cmdline, worksh: str, proc=None) -> bool:
    """Identity check: is this process EXECUTING worksh (C6 executor shape)?

    Token equality alone still matched `vim work.sh` / `tail -f work.sh`
    (the script itself, not just .e/.o). Matching now requires the shape
    of an executor:
      - a shell (sh/bash/dash) with worksh as a positional argument, or
      - an annoeva entry with 'run' and an adjacent ('-w'|'--worksh', path)
        option pair.
    Path comparison keeps L1 token / L2 basename / L3 realpath+cwd levels.
    Known edge (N4): '--worksh=<path>' equals-form tokens are not matched;
    the wrapper always uses the space form.
    """
    if not worksh or not cmdline:
        return False
    worksh_abs = os.path.abspath(worksh)
    target_real = os.path.realpath(worksh_abs)

    # Shape 1: annoeva run wrapper (entry anchored at argv[0], D5)
    if _annoeva_subcmd(cmdline) == 'run':
        for i in range(len(cmdline) - 1):
            if cmdline[i] in ('-w', '--worksh') and \
                    _arg_path_matches(cmdline[i + 1], worksh, worksh_abs, target_real, proc):
                return True

    # Shape 2: a shell executing the script
    exe = os.path.basename(cmdline[0]) if cmdline[0] else ''
    if exe in ('sh', 'bash', 'dash'):
        for arg in cmdline[1:]:
            if arg and not arg.startswith('-') and \
                    _arg_path_matches(arg, worksh, worksh_abs, target_real, proc):
                return True
    return False


def cmdline_matches_autoconf(cmdline, proid) -> bool:
    """Identity check for an autoconf WORKER (C6: executor shape).

    Requires an annoeva entry + 'autoconf' + adjacent ('-p'|'--projectid',
    proid) pair — arbitrary processes merely mentioning these tokens
    (editors, greps, test harnesses) do not match.
    """
    if not cmdline or not proid:
        return False
    if _annoeva_subcmd(cmdline) != 'autoconf':
        return False
    proid = str(proid)
    for i in range(len(cmdline) - 1):
        if cmdline[i] in ('-p', '--projectid') and cmdline[i + 1] == proid:
            return True
    return False


def resolve_worksh_pid(pid, worksh: str) -> int:
    """Return the identity-verified pid running worksh, 0, or REFUSED(-1).

    Checks the recorded pid first (refuses reused pids), then scans the
    process table. 0 = no executor found (safe to reset). REFUSED = the
    recorded pid exists but could not be verified (AccessDenied) — the
    caller must treat this as 'may be running, abort', NOT 'not running'.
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
            return REFUSED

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


# C15: three-state kill results — callers must distinguish "nothing is
# running" (proceed with delete/rerun) from "could not kill" (abort).
KILLED = 'killed'
NOT_RUNNING = 'not_running'
FAILED = 'failed'
# G6: resolve_worksh_pid sentinel — a recorded pid EXISTS but its identity
# could not be verified (AccessDenied). Distinct from 0 ('no executor'),
# so kill_worksh_tree maps it to FAILED (abort), never NOT_RUNNING (proceed).
REFUSED = -1


def _kill_verified(target: int, matches, sig=signal.SIGTERM) -> str:
    """Kill an identity-verified pid; group-kill only for session leaders.

    matches(cmdline, proc) -> bool is re-checked right before signaling
    (TOCTOU). Non-leaders fall back to the psutil tree walk: their pgid
    belongs to the spawning cron/CLI group (§2.1).
    """
    try:
        proc = psutil.Process(target)
        create_time = proc.create_time()
        pgid = os.getpgid(target)
    except (psutil.NoSuchProcess, ProcessLookupError):
        return NOT_RUNNING
    except (psutil.AccessDenied, PermissionError):
        return KILLED if kill_process_tree(target, sig=sig) else FAILED

    if pgid != target:
        return KILLED if kill_process_tree(target, sig=sig) else FAILED

    try:
        proc = psutil.Process(target)
        if proc.create_time() != create_time or not matches(proc.cmdline(), proc):
            print("kill 前二次校验失败，进程身份已变化，拒杀")
            return FAILED
        os.killpg(pgid, sig)
    except (psutil.NoSuchProcess, ProcessLookupError):
        return NOT_RUNNING
    except (psutil.AccessDenied, PermissionError):
        return KILLED if kill_process_tree(target, sig=sig) else FAILED
    deadline = time.time() + 2
    while time.time() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return KILLED
        time.sleep(0.1)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        return KILLED
    except (PermissionError, OSError):
        return FAILED  # E9: could not escalate — do not claim success
    # SIGKILL was delivered; it cannot be blocked. Survivors at this
    # point are zombies awaiting reaping, not live pipelines.
    return KILLED


def kill_worksh_tree(pid, worksh: str, sig=signal.SIGTERM) -> str:
    """Kill a project's work.sh process tree after identity verification.

    Returns (C15 three-state):
        KILLED:      a matching process (tree/group) was terminated
        NOT_RUNNING: no matching process exists — safe to delete/rerun
        FAILED:      a process may be running but could not be verified
                     or killed — callers must abort and ask for a human
    """
    if not worksh:
        print("worksh 路径为空，无法验证进程身份，拒绝 kill")
        return FAILED
    target = resolve_worksh_pid(pid, worksh)
    if target == REFUSED:
        return FAILED  # G6: could not verify ≠ not running; abort, don't orphan
    if not target:
        return NOT_RUNNING
    return _kill_verified(target, lambda cmd, proc: cmdline_matches_worksh(cmd, worksh, proc), sig)


def kill_autoconf_worker(proid: str, sig=signal.SIGTERM) -> str:
    """C20: terminate a live autoconf worker (delete/rerun must not leave
    it writing into a removed/reset project). Same three-state semantics."""
    target = 0
    for proc in psutil.process_iter(['pid', 'cmdline']):
        try:
            cmdline = proc.info.get('cmdline') or []
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if cmdline_matches_autoconf(cmdline, proid):
            target = proc.info['pid']
            break
    if not target:
        return NOT_RUNNING
    return _kill_verified(target, lambda cmd, proc: cmdline_matches_autoconf(cmd, proid), sig)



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
            print("进程树已成功终止")
            return True
        except psutil.TimeoutExpired:
            # 如果超时，强制杀死父进程
            try:
                parent.kill()
                print(f"强制杀死父进程 PID {pid}")
                return True
            except psutil.NoSuchProcess:
                print("父进程已退出")
                return True
                
    except psutil.NoSuchProcess:
        print(f"进程 {pid} 在操作过程中已退出")
        return True
    except Exception as e:
        print(f"终止进程树时发生错误: {e}")
        return False
    

