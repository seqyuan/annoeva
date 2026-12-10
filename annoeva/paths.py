"""Single source of truth for annoeva's on-disk locations (B17).

ANNOEVA_HOME env var overrides the default ~/.annoeva.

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

# B5/D9's network-fs warning (warn_if_network_fs) was removed on the
# maintainer's ruling: the deployment's storage layout is an operator
# decision, not something the software should nag about. SQLite WAL and
# flock still assume local-disk semantics — that requirement is documented
# in README, not enforced at runtime.
