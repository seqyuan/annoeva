#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto bioinformatics workflow monitor system for SGE environment.

This module provides a command-line interface for monitoring and managing
bioinformatics workflows in an SGE cluster environment.

Features:
- Project monitoring and status tracking
- Automatic pipeline execution
- Cron-based job management
- Project statistics and reporting
"""

import sys
import warnings
from typing import Optional
import importlib.resources
import click

from annoeva.db.update_db import cron, addproject, rerun, stat, dele, run, doctor, autoconf_worker
from annoeva.config import (
    cronlist,
    personal_config,
    add_config_autoconf
)
from annoeva._utils import get_annoeva_cron_cmd, decorate_shell

# Suppress warnings
warnings.filterwarnings("ignore")

from annoeva.paths import DB_DIR, CONF_PATH  # B17: single source of truth

def get_version():
    """Get package version dynamically."""
    import importlib.metadata
    try:
        return importlib.metadata.version("annoeva")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"

@click.group()
@click.version_option(version=get_version(), prog_name="annoeva")
def main() -> None:
    """Main command group for annoeva CLI.
    
    This serves as the entry point for all subcommands.
    """
    ########### add cron when user run conf command ###########
    
    #personal_config()
    #crnlist = cronlist(confpath=f'{DB_DIR}/annoeva.yaml', program=get_annoeva_path())
    #crnlist.add_cron()

# ------------------------------------------------------------------------------------
@main.command(name="addproject")
@click.option('--projectid', '-p', required=True,
              help="Unique project identifier (e.g., 'XS05KF23080-21')")
@click.option('--pipetype', '-t', default='scrna',
              help="Pipeline type (default: 'scrna')")
@click.option('--workdir', '-d', required=True,
              help="Project working directory containing info/, Filter/, and Analysis/ subdirectories")
def addproject_cli(projectid: Optional[str], pipetype: str, workdir: str) -> None:
    """Add a new project to the monitoring system.
    
    Args:
        projectid: Unique identifier for the project
        pipetype: Type of analysis pipeline to use
        workdir: Path to project directory containing required subdirectories
        
    The system will automatically start analysis if both info/info.xlsx and 
    Filter/GO.sign files are detected in the project directory.
    """
    addproject(projectid, pipetype, workdir)

# ------------------------------------------------------------------------------------
@main.command(name="stat")
@click.option('--all', '-a', is_flag=True,
              help="show all projects' statistics")
@click.option('--projectid', '-p', default=None,
              help="Project ID to show detailed statistics. If not provided, shows summary for all projects")
def stat_cli(projectid: Optional[str], all: bool) -> None:
    """Display project statistics and status.
    
    Args:
        projectid: Optional project identifier. When provided, shows detailed
                   stdout/stderr for the specific project. When omitted, shows
                   summary statistics for all monitored projects.
    """
    stat(projectid, all)

# ------------------------------------------------------------------------------------
@main.command(name="rerun")
@click.option('--projectid', '-p', required=True,
              help="Project ID to resubmit")
@click.option('--all', '-a', is_flag=True,
              help="rerun from autoconf")

def rerun_cli(projectid: str, all: bool) -> None:
    """Reset a project so the next cron pass reruns its analysis.
    
    Args:
        projectid: Identifier of the project to resubmit
        all: Also reset dirstat/info/data/autoconf for a full re-scan

    Without --all, an existing work.sh.sign marks the project done
    directly (no kill, no rerun) — the operator handover path. Remove
    the sign first (or use --all) to force an actual rerun.

    Works from any pstat. A running project is identity-verified and
    terminated first; if termination fails the rerun aborts (exit 1).
    """
    if not rerun(projectid, all):
        sys.exit(1)
    
    

# ------------------------------------------------------------------------------------
@main.command(name="delete")
@click.option('--projectid', '-p', required=True,
              help="Project ID to delete")
def delete_cli(projectid: str) -> None:
    """Remove a project from the monitoring system.
    
    Args:
        projectid: Identifier of the project to remove
        
    This command permanently removes the project from the annoeva
    database. Running processes are identity-verified and terminated
    first; if termination fails the delete aborts (exit 1).
    """
    if not dele(projectid):
        sys.exit(1)

# ------------------------------------------------------------------------------------
@main.command(name="cron")
@click.option('--mode', '-m', default=1, type=click.IntRange(1, 2),
              help="Cron job mode: 1 - Update database, 2 - Cleanup old projects")
def cron_cli(mode: int) -> None:
    """Perform scheduled maintenance tasks.
    
    Args:
        mode: Operation mode (1 or 2)
            1: Check and update the AutoFlow database
            2: Clean up projects finished or failed more than a month ago
    """
    cron(mode)


@main.command(name="pautoconf")
@click.option('--autoconf_path', '-a', required=True,
              help="Path to auto configuration file")
@click.option('--pipetype', '-t', default='scrna',
              help="Product type identifier (default: 'scrna')")
def pautoconf_cli(autoconf_path: str, pipetype: str) -> None:
    """Add autoconf path for specified product type.
    
    Args:
        autoconf_path: Path to auto configuration file
        pipetype: Product type identifier (default: 'scrna')
    """
    try:
        yaml_conf = add_config_autoconf(autoconf_path=autoconf_path, ptype=pipetype)
        click.echo(f"Successfully added autoconf path\n{pipetype}: {autoconf_path}\n{yaml_conf}")
    except Exception as e:
        click.echo(f"Error adding autoconf path: {str(e)}", err=True)
        
        
@main.command(name="conf")
def conf_cli() -> None:
    """check config file
    """
    # The EFFECTIVE user config first — the packaged path used to be the
    # only one printed, misleading users into editing site-packages,
    # whose edits are wiped by the next pip upgrade.
    print(f"生效配置文件（自定义请写这里，升级不会覆盖）: {CONF_PATH}")
    with importlib.resources.path("annoeva.config", "evaconf.yaml") as confpath:
        print(f"包内默认配置（只读，升级会被替换，请勿编辑）: {str(confpath)}")
        
    # add cron when user run conf command
    personal_config()
    try:
        program = get_annoeva_cron_cmd()
    except RuntimeError as e:
        click.echo(str(e), err=True)
        return
    crnlist = cronlist(confpath=f'{DB_DIR}/annoeva.yaml', program=program)
    crnlist.add_cron()
        
        
@main.command(name="run")
@click.option('--projectid', '-p', required=True,
              help="Project ID to resubmit")
@click.option('--worksh', '-w', required=True,
              help="work.sh filepath")  
@click.option('--force', is_flag=True,
              help="Skip the per-project execution lock (may truncate a running task's .o/.e logs)")
def run_cli(projectid: str, worksh: str, force: bool) -> None:
    """run a project's analysis jobs.
    
    Args:
        projectid: sub_projectid of the project to run
        
    This command will run the project's analysis pipeline by executing
    the work.sh script. Refuses to run while the project lock is held
    unless --force is given.

    Exit codes: 0 = done (or lock held, nothing executed); 1 = err.
    External schedulers can rely on `annoeva run ... && next-step`.
    """
    verdict = run(projectid, worksh, force=force)
    if verdict == 'err':
        sys.exit(1)


@main.command(name="decosh")
@click.argument('worksh', type=click.Path(exists=True, dir_okay=False, resolve_path=True))
def decosh_cli(worksh: str) -> None:
    """Decorate work.sh with the standard head/tail wrapper (idempotent).

    Embedded at the end of autoconf.sh's command chain so that even a
    manually executed autoconf.sh produces a fully wrapped work.sh
    (timing header, success marker, sign write). Already decorated
    scripts pass through untouched.
    """
    decorate_shell(worksh)


@main.command(name="autoconf")
@click.option('--projectid', '-p', required=True,
              help="Project ID to configure")
@click.option('--retry', is_flag=True,
              help="Internal: this is a retry of an already-err autoconf (suppresses first-err notification)")
@click.option('--force', is_flag=True,
              help="Allow regenerating config while the analysis is running (dangerous)")
def autoconf_cli(projectid: str, retry: bool, force: bool) -> None:
    """Run a project's autoconf (worker entry, also usable manually).

    Launched by the cron scan; duplicate execution is prevented by the
    per-project autoconf lock and ownership-guarded state updates.
    """
    autoconf_worker(projectid, retry=retry, force=force)


@main.command(name="doctor")
def doctor_cli() -> None:
    """Check for suspicious workdir entries (relative paths, missing dirs).

    Lists candidates with suggestions; never migrates automatically.
    """
    doctor()


@main.command(name="version")
def version_cli() -> None:
    """Display annoeva version information."""
    import importlib.metadata
    try:
        version = importlib.metadata.version("annoeva")
        print(f"annoeva version {version}")
    except importlib.metadata.PackageNotFoundError:
        print("annoeva version unknown (package not installed)")


# ------------------------------------------------------------------------------------
if __name__ == '__main__':
    main()
