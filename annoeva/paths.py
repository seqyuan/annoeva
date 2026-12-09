"""Single source of truth for annoeva's on-disk locations (B17).

ANNOEVA_HOME env var overrides the default ~/.annoeva (B5: point it at
node-local disk on clusters with NFS homes — SQLite WAL and file locks
are unreliable on network filesystems).

All modules import from here; never re-derive these paths locally.
"""

import os
from pathlib import Path

ANNOEVA_HOME = os.environ.get('ANNOEVA_HOME') or str(Path.home() / '.annoeva')
# D12: normalize immediately — a relative env value means different
# directories in the shell and in cron (cwd=$HOME).
ANNOEVA_HOME = os.path.abspath(os.path.expanduser(ANNOEVA_HOME))

DB_DIR = ANNOEVA_HOME
DB_PATH = os.path.join(ANNOEVA_HOME, 'projects.db')
LOCK_PATH = os.path.join(ANNOEVA_HOME, 'cron.lock')
CONF_PATH = os.path.join(ANNOEVA_HOME, 'annoeva.yaml')
ARCHIVE_DIR = os.path.join(ANNOEVA_HOME, 'archive')
LOCKS_DIR = os.path.join(ANNOEVA_HOME, 'locks')
HEARTBEAT_PATH = os.path.join(ANNOEVA_HOME, 'last_scan.json')
ALERT_STATE_PATH = os.path.join(ANNOEVA_HOME, 'last_alert.json')
NOTIFY_DEDUP_PATH = os.path.join(ANNOEVA_HOME, 'notify_dedup.json')

# D3: single source for the scan period — the crontab schedule, the stall
# threshold and the stat warning must all derive from the same number.
SCAN_INTERVAL_SECONDS = 18 * 60

NETWORK_FS = {'nfs', 'nfs4', 'cifs', 'smbfs', 'lustre', 'glusterfs', 'ceph'}


def fs_type(path):
    """Best-effort filesystem type via /proc/mounts (Linux); None elsewhere."""
    try:
        path = os.path.realpath(path)
        best, fstype = '', None
        with open('/proc/mounts') as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3:
                    mp = parts[1]
                    if path == mp or path.startswith(mp.rstrip('/') + '/'):
                        if len(mp) >= len(best):
                            best, fstype = mp, parts[2]
        return fstype
    except OSError:
        return None


def warn_if_network_fs() -> None:
    """B5/D9: network-fs risk manifests on the CRON side — silence there
    must not mean invisibility. Interactive: print; cron: webhook (24h
    dedup)."""
    import sys
    t = fs_type(ANNOEVA_HOME)
    if t not in NETWORK_FS:
        return
    msg = (f"ANNOEVA_HOME ({ANNOEVA_HOME}) 位于网络文件系统 ({t})，"
           f"SQLite WAL 与文件锁可能不可靠/挂起；"
           f"建议 export ANNOEVA_HOME 指向节点本地盘")
    if sys.stdout.isatty():
        print(f"警告: {msg}")
    else:
        try:
            from annoeva.notify import notify_text_dedup  # lazy: avoid cycle
            notify_text_dedup(f"[annoeva 存储风险] {msg}", 'nfs_home', 86400)
        except Exception:
            pass
