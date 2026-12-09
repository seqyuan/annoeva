"""Webhook error notifications for annoeva.

Opt-in by configuration: if ~/.annoeva/annoeva.yaml contains a non-empty
webhook.url, state transitions to 'err' are pushed to that webhook;
otherwise notification is silently skipped.

Design constraints:
- Notify only on transitions INTO 'err' (callers enforce this), never on
  every autoconf retry, so a broken project cannot spam the channel.
- A failed/slow webhook must never break the cron scan: 5s timeout,
  all exceptions swallowed (printed only). No retry queue.
- Payload format auto-detected from the URL domain (WeCom / Feishu /
  DingTalk), generic {"text": ...} (Slack-compatible) otherwise.
- Standard library only (urllib); no new dependency.
"""

import json
import os
import socket
import time
import fcntl
import urllib.request
from contextlib import contextmanager
from typing import Optional

from annoeva._utils import _get_yaml_data

from annoeva.paths import CONF_PATH, NOTIFY_DEDUP_PATH
WEBHOOK_TIMEOUT_SECONDS = 5
LOG_TAIL_LINES = 5
LOG_TAIL_LINE_MAX_CHARS = 200
LOG_TAIL_READ_BYTES = 16384  # C4: never read a GB-sized stderr into memory
ERROR_DEDUP_SECONDS = 86400  # C3: per (proid, stage) error alert dedup


def get_webhook_url(confpath: Optional[str] = None) -> Optional[str]:
    """Return the configured webhook URL, or None when absent/empty.

    Never raises: a malformed config simply disables notifications.
    """
    confpath = confpath or CONF_PATH
    try:
        if not os.path.isfile(confpath):
            return None
        conf = _get_yaml_data(confpath) or {}
        webhook = conf.get('webhook') or {}
        if not isinstance(webhook, dict):
            return None
        url = str(webhook.get('url') or '').strip()
        return url or None
    except Exception:
        return None


def _read_log_tail(log_path: str) -> str:
    """Last LOG_TAIL_LINES lines, reading at most the final 16KB (C4).

    A GB-sized pipeline stderr must not OOM the wrapper or the cron scan.
    """
    try:
        with open(log_path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - LOG_TAIL_READ_BYTES))
            data = f.read()
    except OSError:
        return '(日志不可读)'
    lines = data.decode('utf-8', errors='replace').splitlines()
    tail = lines[-LOG_TAIL_LINES:]
    return '\n'.join(line[:LOG_TAIL_LINE_MAX_CHARS] for line in tail) or '(日志为空)'


def _build_payload(url: str, text: str) -> dict:
    """Adapt the message body to the webhook platform by URL domain."""
    if 'qyapi.weixin.qq.com' in url or 'oapi.dingtalk.com' in url:
        return {"msgtype": "text", "text": {"content": text}}
    if 'open.feishu.cn' in url or 'open.larksuite.com' in url:
        return {"msg_type": "text", "content": {"text": text}}
    return {"text": text}


def notify_text(text: str) -> bool:
    """Push a free-form message if a webhook URL is configured.

    Returns True on successful send; False on skip/misconfig/failure.
    Never raises: a broken webhook must never break the cron scan.
    """
    try:
        url = get_webhook_url()
        if not url:
            return False
        payload = _build_payload(url, text)
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT_SECONDS):
            pass
        return True
    except Exception as e:
        print(f"webhook 通知发送失败（已忽略）: {e}")
        return False


def _dedup_load() -> dict:
    try:
        with open(NOTIFY_DEDUP_PATH) as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _dedup_save(state: dict) -> None:
    try:
        os.makedirs(os.path.dirname(NOTIFY_DEDUP_PATH), exist_ok=True)
        tmp = NOTIFY_DEDUP_PATH + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(state, f)
        os.replace(tmp, NOTIFY_DEDUP_PATH)
    except OSError:
        pass


def _dedup_hit(key: str, window_seconds: int) -> bool:
    """Read-only check: was this key alerted within the window?"""
    return time.time() - float(_dedup_load().get(key, 0)) < window_seconds


@contextmanager
def _dedup_lock():
    """E5: serialize load-modify-save so a concurrent clear cannot be
    'resurrected' by an in-flight record (and vice versa)."""
    os.makedirs(os.path.dirname(NOTIFY_DEDUP_PATH), exist_ok=True)
    with open(NOTIFY_DEDUP_PATH + '.lock', 'w') as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _dedup_record(key: str) -> None:
    """D1: record ONLY after a successful send — a failed webhook must
    not consume the quota and silence the next 24h."""
    with _dedup_lock():
        state = _dedup_load()
        state[key] = time.time()
        _dedup_save(state)


def dedup_clear(key: str) -> None:
    """D1: a state transition (rerun / done / autoconf Y) starts a NEW
    attempt — its failure deserves a fresh alert, not the old window."""
    with _dedup_lock():
        state = _dedup_load()
        if key in state:
            del state[key]
            _dedup_save(state)


def notify_text_dedup(text: str, key: str, window_seconds: int) -> bool:
    """notify_text with per-key dedup; quota consumed only on success."""
    if _dedup_hit(key, window_seconds):
        return False
    if notify_text(text):
        _dedup_record(key)
        return True
    return False


def notify_error(proid: str, ptype: str, workdir: str, stage: str,
                 log_path: str) -> bool:
    """Push an error notification if a webhook URL is configured.

    Args:
        proid: Project identifier
        ptype: Pipeline type
        workdir: Project working directory
        stage: Failure stage, 'autoconf' or 'work'
        log_path: Path of the stderr log to quote the tail from

    Returns:
        bool: True if a notification was sent successfully, False otherwise
        (skipped, misconfigured, or send failure — never raises).
    """
    # D1: dedup check BEFORE building the text (no wasted 16KB read on a
    # hit); quota recorded only after a successful send. Semantics: one
    # alert per ERR EPISODE — rerun/done/Y clear the key (see dedup_clear).
    key = f'{proid}:{stage}'
    if _dedup_hit(key, ERROR_DEDUP_SECONDS):
        return False
    text = (
        f"[annoeva 报错] host: {socket.gethostname()}\n"
        f"项目: {proid} ({ptype})\n"
        f"阶段: {stage}\n"
        f"目录: {workdir}\n"
        f"日志: {log_path}\n"
        f"--- stderr 末尾 ---\n"
        f"{_read_log_tail(log_path)}"
    )
    if notify_text(text):
        _dedup_record(key)
        return True
    return False
