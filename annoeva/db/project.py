from dataclasses import dataclass
from pandas import Series, isna
import glob
import os
import shlex
import socket
import subprocess
import sys
import datetime
import time
import psutil
from annoeva._utils import (generate_shell, kill_process_tree, kill_worksh_tree,
                            cmdline_matches_worksh, cmdline_matches_autoconf)
from annoeva._utils import NOT_RUNNING
from .database import SQLiteDB
from annoeva.config.conf import get_config_autoconf, get_autoconf_timeout
from annoeva._utils import get_annoeva_argv
from annoeva.notify import notify_error, notify_text_dedup, dedup_clear


WORK_STAT_FINALIZE_GRACE_SECONDS = 5
AUTOCONF_LOG_HISTORY = 10  # 每类日志（.o/.e）保留的历史轮转份数
AUTOCONF_TIMEOUT_SECONDS = 600  # B3: autoconf 正常耗时数倍；可配置 autoconf_timeout_seconds
WRAPPER_LOG_MAX_BYTES = 1_000_000  # B15: wrapper.log 超过此大小轮转一代（.1）


@dataclass 
class Project:
    """
    A class representing a project and its status in the system.
    
    Attributes:
        user (str): The user who owns the project
        proid (str): Unique project identifier
        ptype (str): Project type
        workdir (str): Working directory path
        dirstat (str): Directory status [Y|N]
        info (str): Info file status [Y|N]
        data (str): Data status [Y|N]
        autoconf (str): Auto-config status [Y|N|err]
        worksh (str): work.sh file path
        pid (int): Process ID of running job
        p_args (str): Process arguments
        stime (str): Start time of process
        etime (str): End time of process
        pstat (str): Process status [run|done|err|-]
        run_num (int): Number of times the project has been run
    """
    user: str
    proid: str
    ptype: str
    workdir: str
    dirstat: str
    info: str
    data: str
    autoconf: str
    worksh: str
    pid: int
    p_args: str
    stime: str
    etime: str
    pstat: str
    run_num: int
    conf_pid: int = 0  # batch 4: autoconf worker pid (ownership guard)

    @classmethod
    def from_series(cls, series: Series) -> 'Project':
        """Create a project instance from a pandas Series.
        
        Args:
            series (Series): Pandas Series containing project data
            
        Returns:
            Project: A new project instance
        """
        worksh_val = series['worksh']
        workdir_val = series['workdir']
        return cls(
            user=series['user'],
            proid=series['proid'],
            ptype=series['ptype'],
            workdir='' if isna(workdir_val) else workdir_val,
            dirstat=series['dirstat'],
            info=series['info'],
            data=series['data'],
            autoconf=series['autoconf'],
            worksh='' if isna(worksh_val) else worksh_val,
            pid=series['pid'],
            p_args=series['p_args'],
            stime=series['stime'],
            etime=series['etime'],
            pstat=series['pstat'],
            run_num=int(series['run_num']) if str(series['run_num']).strip().isdigit() else 0,
            conf_pid=(int(series['conf_pid'])
                      if 'conf_pid' in series and str(series['conf_pid']).strip().isdigit()
                      else 0),
        )

    def check_dirstat(self, sqldb: SQLiteDB) -> None:
        """Check and update directory status.
        
        Args:
            sqldb (SQLiteDB): Database connection object
        """
        if self.dirstat == 'Y':
            return
        required = ('info', 'Filter', 'Analysis')
        missing = [d for d in required if not os.path.isdir(f'{self.workdir}/{d}')]
        if not missing:
            self.dirstat = 'Y'
            sqldb.update_tb_value_sql(self.proid, 'dirstat', 'Y')
            sqldb.conn.commit()
        else:
            # B14: make 'stuck at -' diagnosable (note: Linux is
            # case-sensitive, the directory must be lowercase 'info').
            # C21: interactive only — no cron mail every 18 minutes.
            if sys.stdout.isatty():
                print(f"{self.proid} dirstat=N, 缺少子目录: "
                      + ', '.join(f'{self.workdir}/{d}' for d in missing))

    def check_info(self, sqldb: SQLiteDB, infofile: str = 'info/info.xlsx') -> None:
        """Check and update info file status.
        
        Args:
            sqldb (SQLiteDB): Database connection object
            infofile (str, optional): Path to info file. Defaults to 'info/info.xlsx'.
        """
        if self.info == 'Y':
            return
        path = f'{self.workdir}/{infofile}'
        # Existence-only, by design: annoeva never parses the table (autoconf
        # does), and some projects legitimately carry no info sheet — an empty
        # placeholder must therefore count as ready (C18's size>0 gate was
        # removed in v2.3.1 for exactly this case).
        # D7: an isfile/stat race against rm+re-upload must not raise and
        # skip the project's remaining phases for a whole cycle.
        try:
            usable = os.path.isfile(path)
        except OSError:
            usable = False
        if usable:
            self.info = 'Y'
            sqldb.update_tb_value_sql(self.proid, 'info', 'Y')
            sqldb.conn.commit()

    def check_data(self, sqldb: SQLiteDB, datasign: str = "Filter/GO.sign") -> None:
        """Check and update data status.
        
        Args:
            sqldb (SQLiteDB): Database connection object
            datasign (str, optional): Data signature file path. Defaults to "Filter/GO.sign".
        """
        if self.data == 'Y':
            return
        # B18: only write when the value actually changes (the old code
        # committed an unchanged 'N' on every scan).
        if os.path.isfile(f'{self.workdir}/{datasign}'):
            self.data = 'Y'
            sqldb.update_tb_value_sql(self.proid, 'data', self.data)
            sqldb.conn.commit()

    def autoconf_launch(self, sqldb: SQLiteDB, analysis_dir: str = 'Analysis') -> None:
        """Claim autoconf and launch a detached worker (batch 4).

        The cron scan no longer executes autoconf.sh synchronously: a
        hung/slow autoconf only affects its own project, never the scan
        (and the cron lock). Mirrors at_sh_v2: claim -> Popen -> record
        conf_pid. Completion is detected by check_autoconf_stat.
        """
        if self.autoconf in ('Y', 'running'):
            return
        if self.info != 'Y' or self.data != 'Y':
            return
        if self.pstat == 'run':
            return  # never regenerate config under a running analysis
        if not sqldb.claim_tb_value_sql(self.proid, 'autoconf', 'running', ['N', 'err']):
            return
        retry_flags = ['--retry'] if self.autoconf == 'err' else []
        command = [*get_annoeva_argv(), 'autoconf', '-p', self.proid, *retry_flags]
        wrapper_log = f'{self.workdir}/{analysis_dir}/wrapper.log'
        try:
            if os.path.getsize(wrapper_log) > WRAPPER_LOG_MAX_BYTES:
                os.replace(wrapper_log, wrapper_log + '.1')
        except OSError:
            pass
        try:
            with open(wrapper_log, 'a') as logf:
                proc = subprocess.Popen(command, stdout=logf, stderr=logf,
                                        cwd=f'{self.workdir}/{analysis_dir}',
                                        start_new_session=True)
        except Exception as e:
            # Release the claim so the next pass can retry — guarded (F2):
            # only if this attempt still owns the 'running' claim.
            sqldb.cur.execute(
                "UPDATE projects SET autoconf = 'N' "
                "WHERE proid = ? AND autoconf = 'running'",
                (self.proid,))
            sqldb.conn.commit()
            # F1: without this alert the project sits at autoconf='N' and
            # retries silently forever; stat looks identical to 'about to
            # start'. Self-repeating: re-alerts hourly while the fault lasts.
            notify_text_dedup(
                f"[annoeva 启动失败] host: {socket.gethostname()}\n"
                f"项目: {self.proid}（autoconf）\n目录: {self.workdir}\n{e}",
                f'{self.proid}:launch', 3600)
            raise
        self.conf_pid = proc.pid
        self.autoconf = 'running'
        sqldb.update_tb_value_sql(self.proid, 'conf_pid', proc.pid)
        sqldb.conn.commit()

    def autoconf_run(self, sqldb: SQLiteDB, analysis_dir: str = 'Analysis',
                     retry: bool = False) -> None:
        """Worker-side autoconf execution (batch 4).

        Runs inside `annoeva autoconf -p X` under the per-project
        autoconf flock; finalization is ownership-guarded
        (autoconf='running' AND conf_pid=getpid()), exactly like run().
        retry=True suppresses the first-err notification (the transition
        already happened on a previous attempt).
        """
        shell = f'{self.workdir}/{analysis_dir}/autoconf.sh'
        conf_stdout = f'{shell}.o'
        conf_stderr = f'{shell}.e'

        # D4: the running-check comes BEFORE log rotation and BEFORE any
        # log write — a refused attempt does nothing, so it must not
        # consume a history slot nor overwrite the root-cause .e.
        worksh = f'{self.workdir}/{analysis_dir}/work.sh'
        if self._find_running_worksh_pid(worksh):
            print(f'{self.proid}: work.sh 正在执行，拒绝重新生成配置（本次尝试不产生日志）')
            if sqldb.finalize_autoconf_sql(self.proid, 'err', os.getpid()):
                self.autoconf = 'err'
                # E3: no alert here — the previous .e is an unrelated
                # root cause; a refusal is a wait, not a new failure.
            return

        # Preserve the previous attempt's logs before generate_shell
        # wipes autoconf.sh.* and this attempt overwrites .o/.e.
        self._rotate_autoconf_logs(f'{self.workdir}/{analysis_dir}')
        try:
            aufoconf_programe = get_config_autoconf(self.ptype)
        except Exception as e:
            # C26: readable config errors land in autoconf.sh.e, not just
            # a traceback in wrapper.log.
            with open(conf_stdout, 'w'):
                pass
            with open(conf_stderr, 'w') as f:
                f.write(f'配置读取失败: {e}\n')
            self._finalize_autoconf(sqldb, 'err', conf_stderr, retry)
            return
        if aufoconf_programe is None:
            with open(conf_stdout, 'w'):
                pass
            with open(conf_stderr, 'w') as f:
                f.write('autoconf program not found!\n')
            self._finalize_autoconf(sqldb, 'err', conf_stderr, retry)
            return

        # Wrap work.sh inside autoconf.sh itself (decosh): even a MANUAL
        # `sh autoconf.sh` produces a decorated work.sh; a decosh failure
        # fails the whole && chain -> no sign -> 'err', never a raw launch.
        # B7: shlex keeps composite commands working AND quotes spaces.
        annoeva_argv = get_annoeva_argv()
        prog_argv = shlex.split(str(aufoconf_programe))
        content = (shlex.join([*prog_argv, '-in', f'{self.workdir}/{analysis_dir}', '-t', self.ptype])
                   + ' && ' + shlex.join([*annoeva_argv, 'decosh', worksh]))
        try:
            generate_shell(shell, content)
        except Exception as e:
            with open(conf_stdout, 'w'):
                pass
            with open(conf_stderr, 'w') as f:
                f.write(f'{e}\n')
            self._finalize_autoconf(sqldb, 'err', conf_stderr, retry)
            return

        timeout_seconds = get_autoconf_timeout(AUTOCONF_TIMEOUT_SECONDS)
        timed_out = False
        with open(conf_stdout, "w") as stdo, open(conf_stderr, "w") as stde:
            tss = subprocess.Popen(['/bin/bash', shell], stdout=stdo, stderr=stde)
            try:
                tss.communicate(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                # B3 insurance, now worker-side: a hung autoconf only
                # hurts this project; kill the tree, reap, verdict err.
                kill_process_tree(tss.pid)
                tss.communicate()
                stde.write(f"\nautoconf timeout after {timeout_seconds}s; process tree killed\n")
                stde.flush()
                timed_out = True

        # Sign-file verdict (same convention as work.sh); generate_shell
        # wipes stale autoconf.sh.* each attempt, so a present sign
        # always belongs to this attempt.
        if not timed_out and os.path.isfile(f'{shell}.sign'):
            # C24: the run_num==0 decorate backstop is removed — decosh in
            # the chain and run()'s idempotent self-heal are sufficient.
            value = 'Y'
        else:
            value = 'err'
        self._finalize_autoconf(sqldb, value, conf_stderr, retry)

    def _finalize_autoconf(self, sqldb: SQLiteDB, value: str,
                           conf_stderr: str, retry: bool) -> None:
        """Ownership-guarded finalization + transition-only notification."""
        finalized = sqldb.finalize_autoconf_sql(self.proid, value, os.getpid())
        sqldb.update_tb_value_sql(self.proid, 'conf_stde', conf_stderr)
        sqldb.conn.commit()
        if finalized:
            self.autoconf = value
            if value == 'Y':
                dedup_clear(f'{self.proid}:autoconf')  # D1: next err is new
            elif not retry:
                notify_error(self.proid, self.ptype, self.workdir, 'autoconf', conf_stderr)

    def _get_current_autoconf(self, sqldb: SQLiteDB) -> str:
        sqldb.cur.execute("SELECT autoconf FROM projects WHERE proid = ?", (self.proid,))
        row = sqldb.cur.fetchone()
        return row[0] if row is not None else self.autoconf

    def _autoconf_worker_alive(self, pid: int) -> bool:
        if pid:
            try:
                proc = psutil.Process(pid)
                if cmdline_matches_autoconf(proc.cmdline(), self.proid):
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        for proc in psutil.process_iter(['pid', 'cmdline']):
            try:
                cmdline = proc.info.get('cmdline') or []
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if cmdline_matches_autoconf(cmdline, self.proid):
                return True
        return False

    def check_autoconf_stat(self, sqldb: SQLiteDB, analysis_dir: str = 'Analysis') -> None:
        """Finalize stale 'running' autoconf (batch 4, mirrors check_work_stat).

        Worker alive -> wait; sign present -> Y; grace + DB recheck ->
        err. The conditional UPDATE's rowcount decides notification, so
        the worker and this method are naturally exclusive (exactly one
        notification). Also replaces the old unconditional running->N
        reset: a live external worker must never be reset.
        """
        if self.autoconf != 'running':
            return
        sign = f'{self.workdir}/{analysis_dir}/autoconf.sh.sign'

        if self._autoconf_worker_alive(self.conf_pid):
            return

        def _finalize(value):
            sqldb.cur.execute(
                "UPDATE projects SET autoconf = ? WHERE proid = ? AND autoconf = 'running'",
                (value, self.proid))
            changed = sqldb.cur.rowcount == 1
            sqldb.conn.commit()
            if changed:
                self.autoconf = value
                if value == 'Y':
                    dedup_clear(f'{self.proid}:autoconf')  # E5: cron path too
            return changed

        if os.path.isfile(sign):
            _finalize('Y')
            return

        time.sleep(WORK_STAT_FINALIZE_GRACE_SECONDS)
        if self._get_current_autoconf(sqldb) != 'running':
            return
        if self._autoconf_worker_alive(self.conf_pid):
            return
        value = 'Y' if os.path.isfile(sign) else 'err'
        if _finalize(value) and value == 'err':
            notify_error(self.proid, self.ptype, self.workdir, 'autoconf',
                         f'{self.workdir}/{analysis_dir}/autoconf.sh.e')

    def _rotate_autoconf_logs(self, analysis_path: str) -> None:
        """Preserve previous autoconf logs under timestamped names.

        Rotated files are named autoconf_<YYYYmmdd_HHMMSS>.o/.e so they do
        NOT match generate_shell's `autoconf.sh.*` cleanup glob and survive
        subsequent retries. History is capped at AUTOCONF_LOG_HISTORY files
        per suffix so a persistent 'err' retry loop cannot fill the disk.
        """
        shell = f'{analysis_path}/autoconf.sh'
        ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        for suffix in ('.o', '.e'):
            src = shell + suffix
            try:
                if os.path.getsize(src) > 0:
                    os.replace(src, f'{analysis_path}/autoconf_{ts}{suffix}')
            except OSError:
                pass
        for suffix in ('.o', '.e'):
            history = sorted(glob.glob(f'{analysis_path}/autoconf_*{suffix}'))
            for old in history[:-AUTOCONF_LOG_HISTORY]:
                try:
                    os.remove(old)
                except OSError:
                    pass

    def at_sh_v2(self, sqldb: SQLiteDB, analysis_dir: str = 'Analysis') -> None:
        """Execute the work shell script for the project.
        
        Args:
            sqldb (SQLiteDB): Database connection object
            analysis_dir (str, optional): Analysis directory name. Defaults to 'Analysis'.
        """
   
        if self.autoconf != 'Y':
            return
            
        if self.pstat != '-':
            return

        # Atomic claim '-' -> 'run' BEFORE launching: if a manual cron and
        # the crontab cron both read pstat='-', only one conditional UPDATE
        # can win, so work.sh is never started twice.
        if not sqldb.claim_tb_value_sql(self.proid, 'pstat', 'run', ['-']):
            return

        program = get_annoeva_argv()
        worksh = f'{self.workdir}/{analysis_dir}/work.sh'
        command = [*program, 'run', '-p', self.proid, '-w', worksh]
        # B15: wrapper stdout/stderr go to wrapper.log (append, capped)
        # instead of DEVNULL — wrapper-side exceptions are no longer silent.
        wrapper_log = f'{self.workdir}/{analysis_dir}/wrapper.log'
        try:
            if os.path.getsize(wrapper_log) > WRAPPER_LOG_MAX_BYTES:
                os.replace(wrapper_log, wrapper_log + '.1')
        except OSError:
            pass
        try:
            # B1: cwd= instead of os.chdir — no process-wide side effect
            # on the serial cron scan loop.
            with open(wrapper_log, 'a') as logf:
                proc = subprocess.Popen(command, stdout=logf, stderr=logf,
                                        cwd=f'{self.workdir}/{analysis_dir}',
                                        start_new_session=True)
        except Exception as e:
            # G7 (maintainer ruling): a work-side launch failure is err, NOT
            # '-' — no self-heal / auto-retry (unlike autoconf, which keeps
            # retrying from 'N'). err leaves the scan set (run/'-'), so this
            # alerts once per episode and the operator must rerun after
            # fixing the cause; rerun clears :launch (G3). Guarded run->err
            # (F2) so a concurrent delete/rerun is never clobbered.
            etime = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self._finalize_pstat(sqldb, 'err', etime)
            notify_text_dedup(
                f"[annoeva 启动失败] host: {socket.gethostname()}\n"
                f"项目: {self.proid}\n目录: {self.workdir}\n{e}",
                f'{self.proid}:launch', 3600)
            raise
        self.pid = proc.pid
        self.p_args = ' '.join(command)
        self.worksh = worksh
        self.stime = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.pstat = 'run'

        # H5: record the launch GUARDED on the claim still being ours. A
        # concurrent rerun can reset pstat to '-' inside this window (it
        # spans open()+Popen — tens of ms on NFS); writing pid/stime blindly
        # then produced the self-contradictory row pstat='-' with pid/stime
        # set, i.e. a live wrapper the scan will never examine (it only
        # tracks pstat='run'), and the next pass would spawn a second one.
        sqldb.cur.execute(
            "UPDATE projects SET pid = ?, p_args = ?, worksh = ?, stime = ? "
            "WHERE proid = ? AND pstat = 'run'",
            (self.pid, self.p_args, self.worksh, self.stime, self.proid))
        claimed = sqldb.cur.rowcount == 1
        sqldb.conn.commit()
        if not claimed:
            # The decision that justified this launch was revoked
            # mid-flight: this wrapper must not survive as an untracked
            # orphan. Kill it (its own session group, identity verified).
            print(f"{self.proid} 启动期间状态已被重置，终止本次派生的进程 {self.pid}")
            result = kill_worksh_tree(self.pid, worksh)
            if result == NOT_RUNNING and proc.poll() is None:
                # A just-forked child can be missed by the identity scan.
                # It is OUR child, so terminate it directly.
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    pass
            return

    def _get_current_pstat(self, sqldb: SQLiteDB) -> str:
        sqldb.cur.execute("SELECT pstat FROM projects WHERE proid = ?", (self.proid,))
        row = sqldb.cur.fetchone()
        if row is None:
            return self.pstat
        return row[0]

    def _finalize_pstat(self, sqldb: SQLiteDB, value: str, etime: str) -> bool:
        """F2: ownership-guarded finalization, mirroring check_autoconf_stat.

        UPDATE only while the row still says 'run': a concurrent delete
        (row gone) or rerun (pstat='-') must not be clobbered, and a
        vanished row must never fire an err alert. rowcount decides
        notification — same contract as the autoconf side.
        """
        sqldb.cur.execute(
            "UPDATE projects SET pstat = ?, etime = ? "
            "WHERE proid = ? AND pstat = 'run'",
            (value, etime, self.proid))
        changed = sqldb.cur.rowcount == 1
        sqldb.conn.commit()
        if changed:
            self.pstat = value
        return changed

    def _process_matches_worksh(self, pid: int, worksh: str) -> bool:
        if not pid:
            return False
        try:
            proc = psutil.Process(pid)
            cmdline = proc.cmdline()
        except psutil.NoSuchProcess:
            return False
        except psutil.AccessDenied:
            # B6: conservative False; the old `return pid_exists(pid)`
            # was an identity-check backdoor on pid reuse.
            return False
        return cmdline_matches_worksh(cmdline, worksh, proc)

    def _find_running_worksh_pid(self, worksh: str) -> int:
        for proc in psutil.process_iter(['pid', 'cmdline']):
            try:
                cmdline = proc.info.get('cmdline') or []
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if cmdline_matches_worksh(cmdline, worksh, proc):
                return proc.info['pid']
        return 0

    def check_work_stat(self, sqldb: SQLiteDB, analysis_dir: str = 'Analysis') -> None:
        """Check and update the work status of the project.
        
        Args:
            sqldb (SQLiteDB): Database connection object
            analysis_dir (str, optional): Analysis directory name. Defaults to 'Analysis'.
        """
        if self.pstat != "run":
            return

        sign = f'{self.workdir}/{analysis_dir}/work.sh.sign'
        worksh = self.worksh or f'{self.workdir}/{analysis_dir}/work.sh'
        try:
            pid = int(self.pid)
        except (TypeError, ValueError):
            pid = None

        if pid and self._process_matches_worksh(pid, worksh):
            return

        running_pid = self._find_running_worksh_pid(worksh)
        if running_pid:
            if running_pid != pid:
                # H3: same ownership guard as every other write. A stale
                # snapshot must not stamp a pid onto a row that rerun has
                # already reset to '-' (that produced pstat='-' + pid, the
                # self-contradictory state an operator cannot interpret).
                sqldb.cur.execute(
                    "UPDATE projects SET pid = ? WHERE proid = ? AND pstat = 'run'",
                    (running_pid, self.proid))
                if sqldb.cur.rowcount == 1:
                    self.pid = running_pid
                sqldb.conn.commit()
            return

        if os.path.isfile(sign):
            etime = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            if self._finalize_pstat(sqldb, 'done', etime):
                dedup_clear(f'{self.proid}:work')  # E5: cron-finalized done too
            return

        time.sleep(WORK_STAT_FINALIZE_GRACE_SECONDS)
        if self._get_current_pstat(sqldb) != 'run':
            return

        if (pid and self._process_matches_worksh(pid, worksh)) or self._find_running_worksh_pid(worksh):
            return

        value = 'done' if os.path.isfile(sign) else 'err'
        etime = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        changed = self._finalize_pstat(sqldb, value, etime)
        if changed and value == 'done':
            dedup_clear(f'{self.proid}:work')  # E5
        if changed and value == 'err':
            # F2: only a real run -> err transition (rowcount==1) notifies.
            # A deleted row or a concurrent rerun reset is NOT a transition;
            # run() notifies only when IT finalized, so exactly one of the
            # two paths sends the notification.
            notify_error(self.proid, self.ptype, self.workdir, 'work', f'{worksh}.e')
        return
