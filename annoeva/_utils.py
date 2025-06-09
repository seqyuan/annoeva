"""Utility functions for Annoeva package.

This module provides various helper functions for shell script generation,
YAML file handling, and terminal output formatting.
"""

# Standard library imports
import glob
import os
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
        f.write('echo ' + finish_string + ' > ' + shell + '.sign\n')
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
    
    # Clean up any existing related files
    for file in glob.glob(shell + '.*'):
        os.remove(file)
        
    # Read existing script content
    cmd = 'cat ' + shell
    content = os.popen(cmd).read().rstrip()
    
    # Write decorated shell script
    with open(shell, 'w') as f:
        f.write('#!/bin/bash\n')
        f.write('echo ==========start at : `date -d today +"%Y-%m-%d %H:%M:%S"` ==========\n')
        f.write(content + ' && ' + '\\\n')
        f.write('echo -e \"\\n\"==========end at : `date -d today +"%Y-%m-%d %H:%M:%S"` ========== && \\\n')
        f.write('echo -e \"\\n\"' + finish_string + ' 1>&2 && \\\n')
        f.write('echo ' + finish_string + ' > ' + shell + '.sign\n')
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

def get_annoeva_path() -> str:
    try:
        from importlib.metadata import distribution
        dist = distribution("annoeva")  # 替换为你的包名
        scripts_dir = Path(dist.locate_file("")).parent.parent.parent / "bin"
        return str(scripts_dir / "annoeva")
    except Exception:
        return "路径未找到"

def kill_process_tree(pid, sig=signal.SIGTERM):
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return  # 进程已不存在

    try:
        # 1. 先暂停父进程（防止产生新子进程）
        parent.suspend()  # 发送SIGSTOP
        print(f"已暂停父进程 {parent.args}")

        # 2. 获取并终止所有现有子进程
        children = parent.children(recursive=True)
        for child in children:
            try:
                child.send_signal(sig)
                print(f"已终止子进程 {child.args}")
            except psutil.NoSuchProcess:
                pass

        # 3. 等待子进程退出（可选）
        time.sleep(0.5)  # 给子进程时间退出

        # 4. 最后终止父进程
        parent.send_signal(sig)
        print(f"已终止父进程 {parent.args}")

        # 5. 恢复父进程（如果还没退出）以确保它能处理信号
        parent.resume()  # 发送SIGCONT
    except psutil.NoSuchProcess:
        pass  # 进程已退出
    

