import os
import sqlite3
from dataclasses import dataclass, field
from annoeva._utils import (kill_worksh_tree, resolve_worksh_pid,
                            kill_autoconf_worker, FAILED)
from pandas import read_sql

VALID_COLUMNS = ['id', 'user', 'proid', 'ptype', 'workdir', 'dirstat',
                 'info', 'data', 'autoconf', 'conf_stde', 'worksh',
                 'pid', 'p_args', 'stime', 'etime', 'pstat', 'run_num',
                 'conf_pid']

@dataclass
class SQLiteDB:
    """
    A class to manage SQLite database operations for project tracking.
    
    Attributes:
        dbpath (str): Path to the SQLite database file
        conn (sqlite3.Connection): Database connection object
        cur (sqlite3.Cursor): Database cursor object
    """

    dbpath: str
    conn: sqlite3.Connection = field(init=False)
    cur: sqlite3.Cursor = field(init=False)

    def __post_init__(self):
        # 确保数据库目录存在
        db_dir = os.path.dirname(os.path.abspath(os.path.expanduser(self.dbpath)))
        os.makedirs(db_dir, exist_ok=True)
        
        # 使用check_same_thread=False允许多线程访问
        self.conn = sqlite3.connect(
            os.path.expanduser(self.dbpath), 
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES
        )
        self.conn.execute('PRAGMA journal_mode=WAL')  # 启用写入日志模式
        # F4: WAL still serializes writers; without busy_timeout a second
        # writer (cron scan / run wrapper / autoconf worker / manual CLI)
        # fails INSTANTLY with 'database is locked'. Wait up to 5s instead.
        self.conn.execute('PRAGMA busy_timeout=5000')
        self.cur = self.conn.cursor()
        # B13: idempotent table creation on every connect, so a fresh
        # install works without running `annoeva conf` first.
        self.crt_tb_sql()

    def crt_tb_sql(self) -> None:  # 确保该方法可被外部调用
        """Create the projects table in the database if it doesn't exist.

        The table contains the following columns:

        id: primary key
        user: user name
        proid: subproject id, unique not null
        ptype: project product type, which product type's autoconf.py program in annoeva.yaml needs to be invoked
        workdir: workdir path
        dirstat: workdir status [Y|N], default: N
        info: info.xlsx file status [Y|N], default: N
        data: data status [Y|N], default: N
        autoconf: auto config status [Y|N|err], default: N
        conf_stde: auto config stderr
        worksh: work.sh file path
        pid: work.sh run pid
        p_args: work.sh run command args
        stime: work.sh execute start time
        etime: work.sh execute end time
        pstat: project status, work.sh execute status [run|done|err|-], default: -
        run_num: project re-run number
        """
        crt_tb_sql_c = """
        create table if not exists projects(
        id integer primary key autoincrement unique not null,
        user text,
        proid text unique not null,
        ptype text,
        workdir text,
        dirstat text,
        info text,
        data text,
        autoconf text,
        conf_stde text,
        worksh text,
        pid integer,
        p_args text,
        stime text,
        etime text,
        pstat text,
        run_num integer
        );"""

        try:
            self.cur.execute(crt_tb_sql_c)
            # Batch 4 migration: CREATE IF NOT EXISTS does not add columns
            # to existing DBs; conf_pid (autoconf worker ownership) must be
            # added idempotently via ALTER TABLE.
            self.cur.execute("PRAGMA table_info(projects)")
            cols = {r[1] for r in self.cur.fetchall()}
            if 'conf_pid' not in cols:
                try:
                    self.cur.execute("ALTER TABLE projects ADD COLUMN conf_pid integer")
                except sqlite3.OperationalError:
                    pass  # C23: concurrent first-open raced us; column exists
            # C19: UNIQUE index backstops the check-then-insert race for
            # identical workdirs (legacy duplicates may block creation —
            # the runtime check still guards those).
            try:
                self.cur.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_workdir ON projects(workdir)")
            except sqlite3.Error:
                pass
            self.conn.commit()
        except sqlite3.Error as e:
            print(f"创建数据库表失败: {str(e)}")
            raise

    def insert_tb_sql(self, proid: str, ptype: str, workdir: str) -> None:
        """Insert a new project record into the database.
        
        Args:
            proid (str): Project ID
            ptype (str): Project type
            workdir (str): Working directory path (normalized to absolute)

        Raises:
            ValueError: If workdir does not exist or is already monitored
            sqlite3.IntegrityError: If proid is missing or duplicated
        """
        import getpass
        username = getpass.getuser()

        # B1: single-point normalization — the only INSERT entry, so dirty
        # paths cannot enter the DB even bypassing the CLI.
        workdir = os.path.abspath(os.path.expanduser(workdir))
        if not os.path.isdir(workdir):
            raise ValueError(f"目录不存在: {workdir}")
        # B1/N3: reject duplicate workdir (realpath catches symlink aliases);
        # two proids on one Analysis dir would race on the same pipeline.
        target_real = os.path.realpath(workdir)
        self.cur.execute("SELECT proid, workdir FROM projects")
        for other_proid, other_workdir in self.cur.fetchall():
            if other_workdir and os.path.realpath(other_workdir) == target_real:
                raise ValueError(f"该目录已由项目 {other_proid} 监控: {workdir}")

        insert_sql = "insert into projects (user, proid, ptype, workdir, dirstat, info, data, autoconf, pstat, run_num) values (?,?,?,?,?,?,?,?,?,?)"
        self.cur.execute(insert_sql, (username, proid, ptype, workdir, 'N', 'N', 'N', 'N', '-', 0))
        self.conn.commit()

    def update_tb_value_sql(self, proid: str, name: str, value: str) -> None:
        """Update a specific field value for a project record.
        
        Args:
            proid (str): Project ID to update
            name (str): Field name to update
            value (str): New value to set
        """
        if name not in VALID_COLUMNS:
            raise ValueError(f"Invalid column name: {name}")
        update_sql = f"UPDATE projects SET {name} = ? WHERE proid = ?"
        self.cur.execute(update_sql, (value, proid))
        self.conn.commit()

    def claim_tb_value_sql(self, proid: str, name: str, new_value: str, expected_values) -> bool:
        """Atomically transition a field from an expected value to a new value.

        Uses a single conditional UPDATE so that concurrent workers cannot
        both claim the same project: SQLite serializes writes, and only the
        worker whose UPDATE actually changes a row (rowcount == 1) wins.

        Args:
            proid (str): Project ID to claim
            name (str): Column name to transition
            new_value (str): Value to set when the claim succeeds
            expected_values (list): Current values that allow the claim

        Returns:
            bool: True if this caller won the claim, False otherwise

        Raises:
            ValueError: If name is not a valid column name
        """
        if name not in VALID_COLUMNS:
            raise ValueError(f"Invalid column name: {name}")
        expected_values = list(expected_values)
        placeholders = ','.join('?' for _ in expected_values)
        claim_sql = f"UPDATE projects SET {name} = ? WHERE proid = ? AND {name} IN ({placeholders})"
        self.cur.execute(claim_sql, (new_value, proid, *expected_values))
        self.conn.commit()
        return self.cur.rowcount == 1

    def finalize_autoconf_sql(self, proid: str, value: str, pid: int) -> bool:
        """Ownership-guarded autoconf finalization (mirrors run()'s guard).

        Only the worker whose conf_pid matches may transition
        'running' -> Y/err; a resurrected old worker cannot clobber a
        newer attempt's state.
        """
        self.cur.execute(
            "UPDATE projects SET autoconf = ? "
            "WHERE proid = ? AND autoconf = 'running' AND conf_pid = ?",
            (value, proid, pid))
        changed = self.cur.rowcount == 1
        self.conn.commit()
        return changed

    def delete_project(self, projectid: str) -> bool:
        """Delete a project record and stop any running processes.
        
        Args:
            projectid (str): Project ID to delete

        Returns:
            bool: True if the row was deleted; False if not found or a
            running process/worker could not be terminated (abort — the
            row is kept so the pipeline never becomes untracked).

        Raises:
            sqlite3.Error: If database operation fails
        """
        try:
            query = "SELECT * FROM projects WHERE proid = ?"
            df = read_sql(query, con=self.conn, params=(projectid,))
            df.reset_index(drop=True, inplace=True)
            
            if df.shape[0] == 0:
                print(f"project {projectid} not found")
                return False

            # B8: kill BEFORE deleting the row — a failed kill must not
            # leave an untracked running pipeline. Hook first (scheduler
            # side), then identity-checked local kill.
            pid = df.loc[0, "pid"]
            # G6: kill is NOT guarded on pstat=='run' — an err row may still
            # have a live (hung) executor; skipping the kill would delete the
            # row and leave an UNTRACKED orphan. Three-state kill is safe to
            # attempt unconditionally (NOT_RUNNING when nothing matches).
            worksh = df.loc[0, "worksh"] or f"{df.loc[0, 'workdir']}/Analysis/work.sh"
            # lazy import: conf imports this module (avoid cycle)
            from annoeva.config.conf import run_kill_hook
            # D6: hook contract is (proid, workdir); pid is a hint.
            verified = resolve_worksh_pid(pid, worksh)
            # E2: '' not 0 — `kill 0` would signal annoeva's own group;
            # REFUSED(-1) is not a pid hint either.
            run_kill_hook(df.loc[0, "ptype"], projectid, df.loc[0, "workdir"],
                          verified if verified and verified > 0 else '')
            result = kill_worksh_tree(pid, worksh)
            if result == FAILED:
                print(f"无法终止项目 {projectid} 的运行进程，删除中止"
                      f"（请人工排查 pid {pid}）")
                return False
            # C20: stop a live autoconf worker before removing the row
            if df.loc[0, "autoconf"] == 'running':
                if kill_autoconf_worker(projectid) == FAILED:
                    print(f"无法终止项目 {projectid} 的 autoconf worker，删除中止")
                    return False

            self.cur.execute("DELETE FROM projects WHERE proid = ?", (projectid,))
            self.conn.commit()
            return True
            
        except sqlite3.Error as e:
            print(f"Database error: {e}")
            self.conn.rollback()
            raise

    def close_db(self) -> None:
        """Close the database connection and cursor."""
        self.cur.close()
        self.conn.close()
