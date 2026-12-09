from dataclasses import dataclass
from pandas import Series
import glob
import os
import shlex
import subprocess
import datetime
import time
import psutil
from annoeva._utils import generate_shell, decorate_shell, kill_process_tree, cmdline_matches_worksh
from .database import SQLiteDB
from annoeva.config.conf import get_config_autoconf, get_autoconf_timeout
from annoeva._utils import get_annoeva_argv
from annoeva.notify import notify_error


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

    @classmethod
    def from_series(cls, series: Series) -> 'Project':
        """Create a project instance from a pandas Series.
        
        Args:
            series (Series): Pandas Series containing project data
            
        Returns:
            Project: A new project instance
        """
        return cls(
            user=series['user'],
            proid=series['proid'],
            ptype=series['ptype'],
            workdir=series['workdir'],
            dirstat=series['dirstat'],
            info=series['info'],
            data=series['data'],
            autoconf=series['autoconf'],
            worksh=series['worksh'],
            pid=series['pid'],
            p_args=series['p_args'],
            stime=series['stime'],
            etime=series['etime'],
            pstat=series['pstat'],
            run_num=int(series['run_num']) if str(series['run_num']).strip().isdigit() else 0,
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
        if os.path.isfile(f'{self.workdir}/{infofile}'):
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

    def autoconf_exe(self, sqldb: SQLiteDB, analysis_dir: str = 'Analysis') -> None:
        """Execute auto-configuration for the project.
        
        Args:
            sqldb (SQLiteDB): Database connection object
            analysis_dir (str, optional): Analysis directory name. Defaults to 'Analysis'.
        """
        shell = f'{self.workdir}/{analysis_dir}/autoconf.sh'
        conf_stdout = f'{shell}.o'
        conf_stderr = f'{shell}.e'

        if self.autoconf == 'Y':
            return
        if self.info == "Y" and self.data == 'Y':
            # Atomic claim: only one concurrent cron pass may execute
            # autoconf.sh for this project. 'err' stays retryable; a stale
            # 'running' claim from a crashed run is reset at scan start
            # (see update_projects_status, protected by the cron file lock).
            if not sqldb.claim_tb_value_sql(self.proid, 'autoconf', 'running', ['N', 'err']):
                return
            # Preserve the previous attempt's logs before generate_shell
            # wipes autoconf.sh.* and this attempt overwrites .o/.e.
            self._rotate_autoconf_logs(f'{self.workdir}/{analysis_dir}')
            # Notify only on the FIRST transition into 'err'; silent on
            # retries of an already-err autoconf (no 18-minute spam).
            was_err = self.autoconf == 'err'
            aufoconf_programe = get_config_autoconf(self.ptype)
            if aufoconf_programe is None:
                self.autoconf = 'err'
                sqldb.update_tb_value_sql(self.proid, 'autoconf', 'err')
                sqldb.update_tb_value_sql(self.proid, 'conf_stde', conf_stderr)
                sqldb.conn.commit()
                with open(conf_stdout, 'w'):
                    pass
                with open(conf_stderr, 'w') as f:
                    f.write(f'autoconf program not found!\n')
                if not was_err:
                    notify_error(self.proid, self.ptype, self.workdir, 'autoconf', conf_stderr)
                return

            # Wrap work.sh inside autoconf.sh itself: even a MANUAL
            # `sh autoconf.sh` then produces a decorated work.sh (sign
            # write, timing header). If decosh fails the whole && chain
            # fails -> no marker/sign -> autoconf 'err', never a raw launch.
            # run()'s idempotent decorate remains a backstop for autoconf.sh
            # files generated by older versions without this line.
            # B7: shlex.split/join keeps composite program commands
            # (e.g. 'sh /path/prog.sh') working AND quotes spaced paths.
            annoeva_argv = get_annoeva_argv()
            worksh = f'{self.workdir}/{analysis_dir}/work.sh'
            prog_argv = shlex.split(str(aufoconf_programe))
            content = (shlex.join([*prog_argv, '-in', f'{self.workdir}/{analysis_dir}', '-t', self.ptype])
                       + ' && ' + shlex.join([*annoeva_argv, 'decosh', worksh]))
            try:
                generate_shell(shell, content)
            except Exception as e:
                self.autoconf = 'err'
                sqldb.update_tb_value_sql(self.proid, 'autoconf', 'err')
                sqldb.update_tb_value_sql(self.proid, 'conf_stde', conf_stderr)
                sqldb.conn.commit()
                with open(conf_stdout, 'w'):
                    pass
                with open(conf_stderr, 'w') as f:
                    f.write(f'{e}\n')
                if not was_err:
                    notify_error(self.proid, self.ptype, self.workdir, 'autoconf', conf_stderr)
                return
        else:
            return

        timeout_seconds = get_autoconf_timeout(AUTOCONF_TIMEOUT_SECONDS)
        timed_out = False
        with open(conf_stdout, "w") as stdo, open(conf_stderr, "w") as stde:
            tss = subprocess.Popen(['sh', shell], stdout=stdo, stderr=stde)
            try:
                tss.communicate(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                # B3: a hung autoconf must not block the cron scan (and
                # the cron lock) forever. Kill the tree, reap the parent
                # (no zombie), then fall through to the 'err' verdict.
                kill_process_tree(tss.pid)
                tss.communicate()
                stde.write(f"\nautoconf timeout after {timeout_seconds}s; process tree killed\n")
                stde.flush()
                timed_out = True

        # Success is determined by the sign file written by generate_shell's
        # && chain (same convention as work.sh), NOT by parsing stderr:
        # any late/async stderr line after the marker used to break the
        # penultimate-line check and flip a successful run to 'err'.
        # generate_shell removes stale autoconf.sh.* (incl. .sign) before
        # each attempt, so a present sign always belongs to this attempt.
        if not timed_out and os.path.isfile(f'{shell}.sign'):
            if self.run_num == 0:
                worksh = f'{self.workdir}/{analysis_dir}/work.sh'
                decorate_shell(worksh)
            self.autoconf = 'Y'
        else:
            self.autoconf = 'err'
            

        sqldb.update_tb_value_sql(self.proid, 'autoconf', self.autoconf)
        sqldb.update_tb_value_sql(self.proid, 'conf_stde', conf_stderr)
        sqldb.conn.commit()
        if self.autoconf == 'err' and not was_err:
            notify_error(self.proid, self.ptype, self.workdir, 'autoconf', conf_stderr)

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
        except Exception:
            # Release the claim so the next cron pass can retry.
            sqldb.update_tb_value_sql(self.proid, 'pstat', '-')
            sqldb.conn.commit()
            raise
        self.pid = proc.pid
        self.p_args = ' '.join(command)
        self.worksh = worksh
        self.stime = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.pstat = 'run'
        
        sqldb.update_tb_value_sql(self.proid, 'pid', self.pid)
        sqldb.update_tb_value_sql(self.proid, 'p_args', self.p_args)
        sqldb.update_tb_value_sql(self.proid, 'worksh', self.worksh)
        sqldb.update_tb_value_sql(self.proid, 'stime', self.stime)
        sqldb.conn.commit()

    def _get_current_pstat(self, sqldb: SQLiteDB) -> str:
        sqldb.cur.execute("SELECT pstat FROM projects WHERE proid = ?", (self.proid,))
        row = sqldb.cur.fetchone()
        if row is None:
            return self.pstat
        return row[0]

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
                self.pid = running_pid
                sqldb.update_tb_value_sql(self.proid, 'pid', self.pid)
                sqldb.conn.commit()
            return

        if os.path.isfile(sign):
            self.pstat = 'done'
            etime = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            sqldb.update_tb_value_sql(self.proid, 'pstat', self.pstat)
            sqldb.update_tb_value_sql(self.proid, 'etime', etime)
            sqldb.conn.commit()
            return

        time.sleep(WORK_STAT_FINALIZE_GRACE_SECONDS)
        if self._get_current_pstat(sqldb) != 'run':
            return

        if (pid and self._process_matches_worksh(pid, worksh)) or self._find_running_worksh_pid(worksh):
            return

        if os.path.isfile(sign):
            self.pstat = 'done'
        else:
            self.pstat = 'err'

        etime = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        sqldb.update_tb_value_sql(self.proid, 'pstat', self.pstat)
        sqldb.update_tb_value_sql(self.proid, 'etime', etime)
        sqldb.conn.commit()
        if self.pstat == 'err':
            # run -> err is by definition a transition (this method only
            # processes pstat='run'); run() notifies only when IT finalized,
            # so exactly one of the two paths sends the notification.
            notify_error(self.proid, self.ptype, self.workdir, 'work', f'{worksh}.e')
        return
