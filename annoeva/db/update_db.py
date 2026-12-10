import os
import re
import sys
import json
import time
import socket
import sqlite3
import fcntl
from contextlib import contextmanager
from typing import Optional
import subprocess
from pandas import read_sql
from annoeva.db import SQLiteDB
from .project import Project
from datetime import datetime, timedelta
from annoeva._utils import (kill_worksh_tree, decorate_shell, _get_yaml_data,
                            resolve_worksh_pid, kill_autoconf_worker, FAILED)
from annoeva.config.conf import run_kill_hook
from annoeva.notify import (notify_error, notify_text, notify_text_dedup,
                            _read_log_tail, dedup_clear)
from annoeva.paths import (DB_PATH, LOCK_PATH, CONF_PATH, HEARTBEAT_PATH,
                           ALERT_STATE_PATH, LOCKS_DIR, ARCHIVE_DIR,
                           SCAN_INTERVAL_SECONDS)
import pandas as pd

# D3: must exceed the scan period — a heartbeat one period old is normal
# (previous pass_end), not a stall. 2x gives the race window headroom.
STALL_THRESHOLD_SECONDS = 2 * SCAN_INTERVAL_SECONDS
ALERT_DEDUP_SECONDS = 3600  # 停摆告警 1 小时内不重发


def _write_heartbeat(proid: str, phase: str) -> None:
    """Record scan progress at each phase START (N1: a stall leaves the
    heartbeat pointing at the exact project/phase where it is stuck)."""
    try:
        os.makedirs(os.path.dirname(HEARTBEAT_PATH), exist_ok=True)
        tmp = HEARTBEAT_PATH + '.tmp'
        with open(tmp, 'w') as f:
            json.dump({'ts': time.time(), 'proid': proid, 'phase': phase}, f)
        os.replace(tmp, HEARTBEAT_PATH)  # C11: atomic — no half-written JSON
    except OSError:
        pass


def _maybe_alert_stall() -> None:
    """Called when the cron lock is held by someone else: if the heartbeat
    is stale beyond the threshold, the holder is likely hung (B3, e.g. an
    uninterruptible NFS syscall that no timeout can rescue). Alert once
    per ALERT_DEDUP_SECONDS — never spam."""
    try:
        with open(HEARTBEAT_PATH) as f:
            hb = json.load(f)
        age = time.time() - float(hb.get('ts', 0))
        if age <= STALL_THRESHOLD_SECONDS:
            return
        last_alert = 0.0
        try:
            with open(ALERT_STATE_PATH) as f:
                last_alert = float(json.load(f).get('ts', 0))
        except (OSError, ValueError):
            pass
        if time.time() - last_alert < ALERT_DEDUP_SECONDS:
            return
        sent = notify_text(
            f"[annoeva 停摆告警] host: {socket.gethostname()}\n"
            f"扫描心跳已 {int(age // 60)} 分钟未更新，疑似 cron 扫描挂死\n"
            f"最后停在: 项目 {hb.get('proid')} / 阶段 {hb.get('phase')}\n"
            f"请检查该项目的 autoconf/存储挂载，必要时终止持锁的 cron 进程"
        )
        if sent:
            with open(ALERT_STATE_PATH, 'w') as f:
                json.dump({'ts': time.time()}, f)
    except (OSError, ValueError):
        pass


@contextmanager
def cron_lock(lockpath: Optional[str] = None):
    """Non-blocking exclusive file lock serializing cron -m 1 invocations.

    Prevents a manual `annoeva cron -m 1` from racing with the crontab
    invocation (or two overlapping crontab ticks). The lock is released
    automatically by the OS if the holder process dies.

    Yields:
        bool: True if the lock was acquired, False if another cron holds it.
    """
    lockpath = lockpath or LOCK_PATH
    os.makedirs(os.path.dirname(lockpath), exist_ok=True)
    lockfile = open(lockpath, 'w')
    acquired = False
    try:
        try:
            fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            fcntl.flock(lockfile.fileno(), fcntl.LOCK_UN)
        lockfile.close()


def update_projects_status() -> None:
    """Update the status of all running or pending projects.
    
    This function checks and updates the directory status, info file status,
    data status, auto-configuration status, and work status for each project.

    Must be called while holding cron_lock(): the stale-claim reset below
    relies on no other cron pass running concurrently.
    
    Raises:
        sqlite3.Error: If database operation fails
    """
    tbj = None
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        # Batch 4: the old unconditional running->N reset is GONE — a
        # 'running' autoconf may be a live external worker; stale claims
        # converge via check_autoconf_stat (probe + sign + grace).
        query = '''
            SELECT * FROM projects 
            WHERE pstat IN ('run', '-')
        '''
        projects = read_sql(query, con=tbj.conn)
        # C11: pass-boundary heartbeats — a healthy empty scan also beats,
        # and pass_end carries duration/count as a performance datapoint.
        pass_t0 = time.time()
        _write_heartbeat('', 'pass_start')
        errors = 0  # F5: a scan where every project throws must not be green
        
        for i, row in projects.iterrows():
            try:
                pro = Project.from_series(row)
                # B3/N1: heartbeat at each phase start — a hang leaves the
                # file pointing at the exact crime scene.
                for phase, step in (
                    ('dirstat', pro.check_dirstat),
                    ('info', pro.check_info),
                    ('data', pro.check_data),
                    ('autoconf', pro.autoconf_launch),
                    ('autoconf_stat', pro.check_autoconf_stat),
                    ('launch', pro.at_sh_v2),
                    ('stat', pro.check_work_stat),
                ):
                    _write_heartbeat(row['proid'], phase)
                    step(tbj)
            except Exception as e:
                errors += 1
                print(f"Error processing project {row['proid']}: {str(e)}")
                continue
        _write_heartbeat('', 'pass_end')
        try:
            with open(HEARTBEAT_PATH) as f:
                hb = json.load(f)
            hb.update({'projects': int(projects.shape[0]),
                       'seconds': round(time.time() - pass_t0, 1),
                       'errors': errors})
            tmp = HEARTBEAT_PATH + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(hb, f)
            os.replace(tmp, HEARTBEAT_PATH)
        except (OSError, ValueError):
            pass
                
    except sqlite3.Error as e:
        print(f"Database error: {e}")
        raise
    finally:
        if tbj:
            tbj.close_db()

def _check_cronnode() -> bool:
    """B5: cron may only run on the configured cronnode. Manual
    stat/rerun/delete stay unrestricted (they are the escape hatch)."""
    try:
        if os.path.isfile(CONF_PATH):
            conf = _get_yaml_data(CONF_PATH) or {}
            node = conf.get('cronnode')
            if node:
                # C10: normalize short-name vs FQDN and case
                configured = str(node).split('.')[0].casefold()
                local = socket.gethostname().split('.')[0].casefold()
                if configured != local:
                    msg = (f"cronnode 为 {node}，本机为 {socket.gethostname()}；"
                           f"拒绝在本节点执行 cron（人工 stat/rerun/delete 不受限）")
                    print(msg)
                    notify_text_dedup(f"[annoeva cronnode 不匹配] {msg}", 'cronnode', 3600)
                    return False
    except Exception:
        pass
    return True


def cleanup_old_projects(days: int = 30) -> None:
    """B11: archive then delete finished/failed projects older than `days`.

    The cutoff is computed in Python from the SAME clock that writes
    etime (datetime.now, local time) — SQLite datetime('now') is UTC and
    would skew the boundary by the TZ offset. Empty/NULL etime is guarded
    (empty string sorts before any date and would be mass-deleted).
    """
    cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    tbj = None
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        df = read_sql(
            "SELECT * FROM projects WHERE pstat IN ('done','err') "
            "AND etime IS NOT NULL AND etime <> '' AND etime < ?",
            con=tbj.conn, params=(cutoff,))
        if df.shape[0] == 0:
            print("cleanup: 无超过保留期的项目")
            return
        os.makedirs(ARCHIVE_DIR, exist_ok=True)
        archive = os.path.join(
            ARCHIVE_DIR, f"cleanup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
        df.to_csv(archive, index=False)
        for proid in df['proid']:
            tbj.cur.execute("DELETE FROM projects WHERE proid = ?", (proid,))
        tbj.conn.commit()
        print(f"cleanup: 已归档并删除 {df.shape[0]} 个项目 → {archive}")
    finally:
        if tbj:
            tbj.close_db()


def cron(mode: int) -> None:
    """Run periodic tasks based on the specified mode.
    
    Args:
        mode (int): Operation mode (1: update status, 2: clean old projects)
        
    Raises:
        ValueError: If invalid mode is provided
    """
    if mode not in (1, 2):
        print("mode should be 1 or 2")
        sys.exit(1)
    if not _check_cronnode():
        sys.exit(1)
    if mode == 1:
        with cron_lock() as acquired:
            if not acquired:
                print("Another annoeva cron -m 1 is already running; skipping this invocation.")
                _maybe_alert_stall()
                return
            try:
                update_projects_status()
            except Exception as e:
                print(f"Failed to update project status: {e}")
                sys.exit(1)
    elif mode == 2:
        with cron_lock() as acquired:
            if not acquired:
                print("Another annoeva cron is already running; skipping cleanup.")
                return
            try:
                cleanup_old_projects()
            except Exception as e:
                print(f"Failed to cleanup old projects: {e}")
                sys.exit(1)

def addproject(projectid: str, pipetype: str, workdir: str) -> None:
    """Add a new project to the database.
    
    Args:
        projectid (str): Unique project identifier
        pipetype (str): Type of pipeline
        workdir (str): Working directory path
        
    Raises:
        sqlite3.Error: If database operation fails
    """
    tbj = None
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        tbj.insert_tb_sql(projectid, pipetype, workdir)
    except ValueError as e:
        print(f"无法添加项目: {e}")
        return
    except sqlite3.IntegrityError as e:
        # B2/D13: distinguish proid conflict from the workdir UNIQUE index
        if 'workdir' in str(e):
            print("该目录已被其他项目监控（并发添加或路径写法差异），请用 annoeva stat 核对")
        else:
            print(f"项目 {projectid} 已存在，如需重跑请用 annoeva rerun -p {projectid}")
        return
    except sqlite3.Error as e:
        print(f"Failed to add project: {e}")
        raise
    finally:
        if tbj:
            tbj.close_db()

def dele(projectid: str) -> bool:
    """Delete a project from the database.
    
    Args:
        projectid (str): Unique project identifier to delete

    Returns:
        bool: True if the row was deleted; False if the project was not
        found or a running process could not be terminated (abort). The
        CLI maps False to exit 1 so external scripts can detect refusal.

    Raises:
        sqlite3.Error: If database operation fails
    """
    tbj = None
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        return tbj.delete_project(projectid)
    except sqlite3.Error as e:
        print(f"Failed to delete project: {e}")
        raise
    finally:
        if tbj:
            tbj.close_db()

def rerun(projectid: str, all: bool) -> bool:
    """Reset a project's status to allow rerunning.

    Returns True on a completed reset, False when aborted (project not
    found, or a running process/worker could not be terminated). The CLI
    maps False to exit 1 — same contract as run's err verdict.

    Sign reconcile (maintainer ruling): WITHOUT --all, an existing
    work.sh.sign is authoritative completion evidence — written by the
    pipeline tail OR created by an operator during an offline handover
    (even while steps are still finishing elsewhere). rerun then marks
    the project 'done' directly (etime = sign mtime): no kill, no
    kill_hook (must not qdel live jobs), no log deletion, no rerun.
    To force an actual rerun of a signed project, remove work.sh.sign
    first or use --all.

    With all=True, dirstat/info/data/autoconf are reset to 'N' so the next
    cron pass re-scans them: if info/info.xlsx has been deleted the project
    waits at '-' until a new one is uploaded; if it still exists it is
    reused (a warning is printed). --all is an explicit full rerun: it
    still removes work.sh.sign/.o/.e so a wrapper dying before
    _execute_run's own sign cleanup can never let check_work_stat verdict
    'done' from a previous attempt's sign. The plain (no-sign) reset path
    removes only .o/.e — the sign is absent by definition there.
    
    Args:
        projectid (str): Unique project identifier to rerun
        all (bool): Rerun from autoconf (full re-scan of info/data)
    Raises:
        sqlite3.Error: If database operation fails
    """
    tbj = None
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        query = '''
            SELECT * FROM projects 
            WHERE proid = ?
        '''
        project = read_sql(query, con=tbj.conn, params=(projectid,))
        if project.shape[0] == 0:
            print(f"Project {projectid} not found")
            return False
        project = Project.from_series(project.iloc[0])
        worksh = project.worksh or f'{project.workdir}/Analysis/work.sh'

        # Sign reconcile: BEFORE any kill/hook/delete. A present sign means
        # "completed" (pipeline tail or operator handover) — marking done
        # must not terminate a pipeline that is legitimately still
        # finishing, nor fire the kill_hook (qdel) at live jobs.
        if not all and os.path.isfile(f'{worksh}.sign'):
            if project.pstat == 'done':
                print(f"项目 {projectid} 已为 done（work.sh.sign 存在），无需操作")
                return True
            try:
                etime = datetime.fromtimestamp(
                    os.path.getmtime(f'{worksh}.sign')).strftime('%Y-%m-%d %H:%M:%S')
            except OSError:
                etime = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            tbj.cur.execute(
                "UPDATE projects SET pstat = 'done', etime = ? "
                "WHERE proid = ? AND pstat IN ('run', '-', 'err')",
                (etime, projectid))
            changed = tbj.cur.rowcount == 1
            tbj.conn.commit()
            if not changed:
                print(f"项目 {projectid} 状态已被并发修改或记录已删除，本次未写入")
                return False
            dedup_clear(f'{projectid}:work')
            print(f"项目 {projectid} 检测到 work.sh.sign，直接判定 done"
                  f"（etime={etime}）；未终止进程、未删除日志、未重跑")
            notify_text(
                f"[annoeva rerun→done] host: {socket.gethostname()}\n"
                f"项目: {project.proid} ({project.ptype})\n"
                f"目录: {project.workdir}\n"
                f"操作: 依据 work.sh.sign 判定 done"
                f"（pstat: {project.pstat} -> done, etime={etime}）")
            return True

        # G6: the kill is NOT guarded on pstat=='run'. An err/'-' row can
        # still have a LIVE executor: check_work_stat finalizes err when it
        # cannot verify a hung wrapper (NFS/quota D-state), so 'err' does not
        # imply 'no process'. Guarding on 'run' skipped the kill and orphaned
        # it (state reset to '-', process alive). The identity-verified
        # three-state kill is safe to attempt unconditionally — NOT_RUNNING
        # when nothing matches.
        # D6: hook contract is (proid, workdir); pid is a HINT — call it
        # unconditionally (SGE orphans outlive local procs after a reboot).
        verified = resolve_worksh_pid(project.pid, worksh)
        # E2: '' not 0 — `kill 0` signals annoeva's own group; REFUSED(-1)
        # is not a pid hint either.
        run_kill_hook(project.ptype, project.proid, project.workdir,
                      verified if verified and verified > 0 else '')
        result = kill_worksh_tree(project.pid, worksh)
        if result == FAILED:
            print(f"无法终止项目 {projectid} 的运行进程，rerun 中止"
                  f"（请人工排查 pid {project.pid}）")
            return False
        # C20: a live autoconf worker must not keep writing into a reset
        # project directory.
        killed_conf = False
        if project.autoconf == 'running':
            if kill_autoconf_worker(projectid) == FAILED:
                print(f"无法终止项目 {projectid} 的 autoconf worker，rerun 中止")
                return False
            killed_conf = True

        # Remove stale artifacts from the previous run. Plain rerun keeps
        # work.sh.sign (absent here by definition — the sign branch above
        # already consumed it when present); --all is an explicit full
        # rerun and drops the sign too (stale-sign false-done defense).
        for suffix in (('.sign', '.o', '.e') if all else ('.o', '.e')):
            try:
                os.remove(worksh + suffix)
            except OSError:
                # F6: ESTALE/EROFS/EACCES are not 'already gone'. Safe to
                # continue here: the wrapper re-deletes the sign before
                # Popen and refuses to run if it still can't (see below).
                pass

        tbj.update_tb_value_sql(projectid, 'pstat', '-')
        tbj.update_tb_value_sql(projectid, 'stime', '')
        tbj.update_tb_value_sql(projectid, 'etime', '')
        tbj.update_tb_value_sql(projectid, 'pid', 0)
        tbj.update_tb_value_sql(projectid, 'p_args', '')
        tbj.update_tb_value_sql(projectid, 'run_num', 2)
        # conf_pid is a worker IDENTITY, not history: left stale, `stat -p`
        # shows a pid that has nothing to do with the project until the
        # next claim overwrites it.
        tbj.update_tb_value_sql(projectid, 'conf_pid', 0)
        if killed_conf and not all:
            # We just killed a config worker mid-flight. Leaving autoconf at
            # 'running' makes the next scan probe a dead pid, judge 'err' and
            # fire a FIRST-err alert for a state rerun itself created.
            # (--all already resets autoconf to 'N' below.)
            tbj.update_tb_value_sql(projectid, 'autoconf', 'N')
        if all:
            tbj.update_tb_value_sql(projectid, 'dirstat', 'N')
            tbj.update_tb_value_sql(projectid, 'info', 'N')
            tbj.update_tb_value_sql(projectid, 'data', 'N')
            tbj.update_tb_value_sql(projectid, 'autoconf', 'N')
            tbj.update_tb_value_sql(projectid, 'conf_stde', '')
            tbj.update_tb_value_sql(projectid, 'run_num', 0)
            triggers = (
                ('info/info.xlsx', f'{project.workdir}/info/info.xlsx'),
                ('Filter/GO.sign', f'{project.workdir}/Filter/GO.sign'),
            )
            present = [name for name, path in triggers if os.path.isfile(path)]
            missing = [name for name, path in triggers if not os.path.isfile(path)]
            if present:
                print(f"注意: {', '.join(present)} 仍存在，下轮扫描将复用；"
                      f"如需更换请先替换或删除，项目将在新文件就位后自动继续")
            if missing:
                print(f"{', '.join(missing)} 已不存在，项目将保持 '-' 等待重新上传，就位后自动继续")
        tbj.conn.commit()
        # D1: rerun is the strongest "this is a NEW attempt" signal —
        # a fresh failure must alert immediately, not wait out the window.
        dedup_clear(f'{projectid}:work')
        dedup_clear(f'{projectid}:autoconf')
        dedup_clear(f'{projectid}:launch')  # G3: same D1 "new episode" rule
        # G8: rerun is a deliberate on-call intervention — leave an audit
        # trail on the webhook (who/what/which mode/prior state). Best-effort:
        # notify_text never raises and skips when no webhook is configured,
        # so it can never break or delay rerun. Only successful reruns notify;
        # an abort (kill FAILED / not found) took no action, so stays silent.
        notify_text(
            f"[annoeva rerun] host: {socket.gethostname()}\n"
            f"项目: {project.proid} ({project.ptype})\n"
            f"目录: {project.workdir}\n"
            f"操作: {'全量重跑 (--all)' if all else '重置运行'}"
            f"（pstat: {project.pstat} -> -）")
        return True
    except sqlite3.Error as e:
        print(f"Failed to reset project status: {e}")
        raise
    finally:
        if tbj:
            tbj.close_db()
        
        
def autoconf_worker(projectid: str, retry: bool = False, force: bool = False) -> None:
    """Execute a project's autoconf under its per-project autoconf flock.

    Batch 4: launched by cron (autoconf_launch) or manually via
    `annoeva autoconf -p X`. Duplicate-execution defenses mirror run():
    atomic claim + local-disk flock + ownership-guarded finalization.
    A free flock proves any previous executor is dead, so taking over a
    stale 'running' claim is safe without polling.
    """
    tbj = None
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        df = read_sql("SELECT * FROM projects WHERE proid = ?",
                      con=tbj.conn, params=(projectid,))
        if df.shape[0] == 0:
            print(f"Project {projectid} not found")
            return
        pro = Project.from_series(df.iloc[0])
        if pro.autoconf == 'Y':
            print(f"项目 {projectid} autoconf 已完成，无需执行")
            return
        if pro.pstat == 'run' and not force:
            print(f"项目 {projectid} 分析进行中，拒绝重新生成配置（如确需请加 --force）")
            return
        safe = re.sub(r'[^\w.-]', '_', str(projectid))  # N2
        with cron_lock(os.path.join(LOCKS_DIR, f'{safe}.autoconf.lock')) as acquired:
            if not acquired:
                print(f"项目 {projectid} 的 autoconf 正在执行，本次退出")
                return
            if pro.autoconf != 'running':
                if not tbj.claim_tb_value_sql(projectid, 'autoconf', 'running', ['N', 'err']):
                    print(f"项目 {projectid} 状态已变更，本次退出")
                    return
                retry = pro.autoconf == 'err'
            tbj.update_tb_value_sql(projectid, 'conf_pid', os.getpid())
            tbj.conn.commit()
            pro.conf_pid = os.getpid()
            pro.autoconf = 'running'
            pro.autoconf_run(tbj, retry=retry)
    finally:
        if tbj:
            tbj.close_db()


def run(projectid: str, worksh: str, force: bool = False) -> Optional[str]:
    """Execute a project's work script under a per-project exclusive lock.

    B9: a non-blocking flock on ANNOEVA_HOME/locks/<proid>.lock (LOCAL
    disk — never the NFS workdir) prevents manual-vs-cron and
    manual-vs-manual double execution, which would also truncate the
    running task's .o/.e logs. --force skips the lock (documented risk).

    Returns the verdict ('done'/'err') so the CLI can exit non-zero on
    failure; None means the lock was held and nothing was executed (a
    benign no-op, kept at exit 0 for backward compatibility).
    """
    if force:
        return _execute_run(projectid, worksh)
    safe = re.sub(r'[^\w.-]', '_', str(projectid))  # N2: no path traversal
    lockpath = os.path.join(LOCKS_DIR, f'{safe}.lock')
    with cron_lock(lockpath) as acquired:
        if not acquired:
            print(f"项目 {projectid} 正在执行（见 annoeva stat -p {projectid}）；"
                  f"如确需强制执行请加 --force（将截断在跑任务的 .o/.e 日志）")
            return None
        return _execute_run(projectid, worksh)


def _execute_run(projectid: str, worksh: str) -> str:
    """Execute a project's work script and update its status.
    
    Args:
        projectid (str): Unique project identifier
        worksh (str): Path to the work.sh script

    Returns:
        str: The verdict — 'done' or 'err' (same value written to the DB
        when this wrapper owns the run). The CLI maps 'err' to exit 1 so
        external schedulers no longer misread failures as success.

    Raises:
        sqlite3.Error: If database operation fails
    """
    # Self-heal: a manually executed autoconf.sh regenerates work.sh WITHOUT
    # the head/tail wrapper (no sign write -> a successful run would be
    # judged 'err'). decorate_shell is idempotent: already decorated
    # scripts pass through untouched.
    if os.path.isfile(worksh):
        decorate_shell(worksh)

    # D11: a stale sign from a previous attempt must never verdict THIS
    # run (under --force two wrappers may overlap; keep the blast radius
    # within the documented risk).
    sign_error = None
    try:
        os.remove(f'{worksh}.sign')
    except FileNotFoundError:
        pass
    except OSError as e:
        # F6: ESTALE/EROFS/EACCES leave the stale sign alive — running now
        # would let the PREVIOUS attempt's sign verdict THIS run (false
        # done). Do not execute; fall through to the guarded err
        # finalization below. A bare early return would leave pstat='run'
        # + stale sign, and cron's check_work_stat would still judge done.
        sign_error = e
        print(f"annoeva: 删除残留 sign 失败（{e}），本次不执行 work.sh")

    pstat = 'err'

    if sign_error is None:
        # Execute the work script (C16: bash — generated headers are #!/bin/bash
        # and pipeline templates commonly use bash syntax; dash would crash)
        with open(f'{worksh}.o', "w") as stdo, open(f'{worksh}.e', "w") as stde:
            proc = subprocess.Popen(['/bin/bash', worksh], stdout=stdo, stderr=stde)
            proc.communicate()

        time.sleep(3)  # let file system updates settle (module-level import)

        if proc.returncode == 0 and os.path.isfile(f'{worksh}.sign'):
            pstat = 'done'
    else:
        # Point the .e (notify_error's log target) at the real cause.
        try:
            with open(f'{worksh}.e', 'w') as stde:
                stde.write(f"annoeva: 无法删除残留 {worksh}.sign（{sign_error}），"
                           f"本次未执行；请修复文件系统后 annoeva rerun -p {projectid}\n")
        except OSError:
            pass
    
    if pstat == 'err':
        print(f'{worksh}.e')

    # G1: etime is the END of the run — compute AFTER communicate(), never
    # before Popen (a 12h pipeline would otherwise record its start time;
    # readers: stat's etime column + two-week filter, cleanup's 30d cutoff).
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    tbj = SQLiteDB(dbpath=DB_PATH)
    try:
        # Only finalize if this project is still 'run' AND still owned by
        # this wrapper process: a concurrent rerun may have killed us
        # (partially) and started a new run whose state we must not clobber.
        # at_sh_v2 records this wrapper's pid, so os.getpid() must match.
        # (A manually invoked `annoeva run` won't match; cron's
        # check_work_stat will finalize it via sign/process detection.)
        tbj.cur.execute(
            "UPDATE projects SET pstat = ?, etime = ? "
            "WHERE proid = ? AND pstat = 'run' AND pid = ?",
            (pstat, now, projectid, os.getpid()),
        )
        finalized = tbj.cur.rowcount == 1
        tbj.conn.commit()
        if not finalized:
            # F3: say the truth instead of letting the operator assume the
            # DB recorded this run (the classic err-project manual rerun).
            # G2: cause-agnostic — not-finalized also happens on --force
            # overlap or a concurrent state change, not only manual runs.
            print(f"注意: 本次执行结果未写入项目状态（项目状态已变更、行已删除，"
                  f"或本次为手动执行）；如需正式重跑请 annoeva rerun -p {projectid}")
        if finalized and pstat == 'done':
            dedup_clear(f'{projectid}:work')  # D1: next err is a new episode
        if finalized and pstat == 'err':
            # rowcount==1 means this wrapper performed the run -> err
            # transition; notify exactly once.
            tbj.cur.execute(
                "SELECT ptype, workdir FROM projects WHERE proid = ?", (projectid,)
            )
            row = tbj.cur.fetchone()
            ptype, workdir = row if row else ('?', '?')
            notify_error(projectid, ptype, workdir, 'work', f'{worksh}.e')
    except sqlite3.Error:
        print(f"Failed to update project {projectid} status")
        raise
    finally:
        tbj.close_db()
    return pstat


def doctor() -> None:
    """Check the DB for suspicious workdir entries (B1 legacy data).

    Lists relative workdirs (with a suggested abspath based on the CURRENT
    directory — the original cwd at insert time is lost, so no automatic
    migration) and missing directories. Human confirms before fixing.
    """
    tbj = None
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        df = read_sql("SELECT proid, workdir FROM projects", con=tbj.conn)
        issues = 0
        for _, row in df.iterrows():
            wd = row['workdir'] or ''
            if not os.path.isabs(wd):
                print(f"[相对路径] {row['proid']}: {wd} → 建议 {os.path.abspath(wd)}"
                      f"（基于当前目录，请人工确认入库时的基准目录）")
                issues += 1
            elif not os.path.isdir(wd):
                print(f"[目录不存在] {row['proid']}: {wd}")
                issues += 1
        if issues == 0:
            print("doctor: 未发现可疑 workdir")
        else:
            print(f"doctor: 共 {issues} 条可疑记录；不自动迁移，请人工确认后修正")
    finally:
        if tbj:
            tbj.close_db()


def _warn_stale_scan() -> None:
    """C11/D8: stat is what the on-call engineer looks at daily — always
    show the last scan's age/size/duration (the data that decides whether
    C12/C13 scale work is ever needed), plus a red warning when stale."""
    try:
        with open(HEARTBEAT_PATH) as f:
            hb = json.load(f)
        age = time.time() - float(hb.get('ts', 0))
        summary = f"最后扫描: {int(age // 60)} 分钟前"
        if 'projects' in hb:
            summary += f" | {hb['projects']} 个项目 | {hb.get('seconds', '?')}s"
        if hb.get('errors'):
            # F5: per-project exceptions were only visible in cron stdout;
            # a systematically failing scan looked like a fast green one.
            summary += (f" | \033[31merrors: {hb['errors']}"
                        f"（项目处理异常，见 cron 日志）\033[0m")
        print(summary)
        if age > 3 * SCAN_INTERVAL_SECONDS:
            print(f"\033[31m警告: cron 已 {int(age // 60)} 分钟未成功扫描"
                  f"（最后: {hb.get('proid') or '-'}/{hb.get('phase')}），"
                  f"请检查 crontab/cronnode/持锁进程\033[0m")
    except (OSError, ValueError):
        print("\033[31m警告: 无扫描心跳记录，cron 可能从未运行（annoeva conf 注册）\033[0m")


def stat(projectid: Optional[str], all: bool) -> None:
    """Display project status information.
    
    Args:
        projectid (Optional[str]): Specific project ID to show details for.
            If None, shows summary status for all projects.
            
    Raises:
        ValueError: If projectid is invalid
        sqlite3.Error: If database operation fails
    """
    # 颜色定义
    PINK = '\033[38;5;213m'
    LIGHT_BLUE = '\033[38;5;117m'
    RESET = '\033[0m'
    tbj = None
    _warn_stale_scan()
    try:
        tbj = SQLiteDB(dbpath=DB_PATH)
        
        if projectid:
            if not isinstance(projectid, str) or len(projectid) == 0:
                raise ValueError("Invalid project ID format")
                
            query = "SELECT * FROM projects WHERE proid = ?"
            df = read_sql(query, con=tbj.conn, params=(projectid,))
            if df.shape[0] == 0:
                print(f"Project {projectid} not found")
                return
            
            status = df.iloc[0].to_dict()
            worksh = status['worksh'] or f"{status['workdir']}/Analysis/work.sh"
            # E10: legacy rows have NULL conf_pid — show '-', not 'None'
            conf_pid = status.get('conf_pid')
            conf_pid_disp = int(conf_pid) if pd.notna(conf_pid) and conf_pid else '-'
            # D8/D14: worker-ization made autoconf='running' a common stuck
            # state — show it, its worker pid, and the relevant log tail.
            status_str = (
                f"{status['proid']} {status['ptype']}\n{status['workdir']}/Analysis\n"
                f"pstat: {status['pstat']}  autoconf: {status['autoconf']}\n"
                f"pid: {status['pid']}  conf_pid: {conf_pid_disp}\n"
                f"work.sh stderr: {worksh}.e")
            print(status_str)
            if status['pstat'] == 'err':
                print(f"--- {worksh}.e 末尾 ---")
                print(_read_log_tail(f'{worksh}.e'))
            elif status['autoconf'] == 'err':
                log = status.get('conf_stde') or f"{status['workdir']}/Analysis/autoconf.sh.e"
                # D14: infinite retry must be VISIBLE — last attempt age
                # from the log's mtime, zero schema changes.
                try:
                    age_min = int((time.time() - os.path.getmtime(log)) // 60)
                    print(f"autoconf 持续失败中（每 {SCAN_INTERVAL_SECONDS // 60} 分钟自动重试，最近尝试 {age_min} 分钟前）")
                except OSError:
                    pass
                print(f"--- {log} 末尾 ---")
                print(_read_log_tail(log))
        else:
            df = read_sql("SELECT * FROM projects", con=tbj.conn)
            
            if all == False:
                df = df[
                    pd.isna(df['etime'])
                    | (df['etime'] == '')
                    | pd.to_datetime(df['etime'], errors='coerce').ge(
                        # DateOffset, NOT Timedelta: numpy>=2.5 deprecates
                        # the generic timedelta unit pandas uses internally
                        # (future error); DateOffset is unaffected.
                        pd.Timestamp.now() - pd.DateOffset(weeks=2)
                    )
                ]
                
                if df.shape[0] > 30:
                    before = df.shape[0]
                    df = df.query('info != "N"')
                    hidden = before - df.shape[0]
                    if hidden:
                        # F7: never hide a just-added project silently.
                        print(f"（已隐藏 {hidden} 个未上传信息表的项目；"
                              f"annoeva stat -a 查看全部）")
            
            df = df[['proid', 'ptype', 'dirstat', 'info', 'data', 'autoconf', 'stime', 'etime', 'pstat']]
            
            if df.shape[0] == 0:
                print("No projects found in database.")
                return
            
            # Define column widths for better alignment
            # proid: 40 = 1.5x the old 27 — real project IDs (batch suffix +
            # sample range) were being cut to 24 chars + '...', i.e. the one
            # string users copy-paste into every other command.
            col_widths = {
                'proid': 40,
                'ptype': 25,
                'dirstat': 7,
                'info': 4,
                'data': 4,
                'autoconf': 8,
                'stime': 19,
                'etime': 19,
                'pstat': 6
            }
            
            # Print header
            header = ""
            separator = ""
            for col in df.columns:
                header += f"{col:<{col_widths[col]}} "
                separator += "-" * col_widths[col] + " "
            
            print(header)
            print(separator)
            
            # Print data rows
            for _, row in df.iterrows():
                row_str = ""
                for col in df.columns:
                    value = str(row[col]) if pd.notna(row[col]) else ""
                    # Truncate if too long (before color formatting)
                    if len(value) > col_widths[col]:
                        value = value[:col_widths[col]-3] + "..."
                    # 颜色高亮
                    color = ""
                    if col in ("autoconf", "pstat") and value == "err":
                        color = PINK
                    elif col == "pstat" and value == "done":
                        color = LIGHT_BLUE
                    if color:
                        value = f"{color}{value}{RESET}"
                    # Pad with spaces to align (accounting for color codes)
                    clean_value = value
                    for code in (PINK, LIGHT_BLUE, RESET):
                        clean_value = clean_value.replace(code, "")
                    padding = col_widths[col] - len(clean_value)
                    if padding > 0:
                        value += ' ' * padding
                    row_str += f"{value} "
                print(row_str)
            
    except sqlite3.Error as e:
        print(f"Database error: {e}")
        #raise
    finally:
        if tbj:
            tbj.close_db()

