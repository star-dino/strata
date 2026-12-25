"""仓外派发及官方事件复核。"""

from datetime import datetime, timezone

from .events import read_events
from .package import pack, verify_pack
from .runner import active, interruptible, run, verify

__all__ = ["utc", "active", "interruptible", "pack", "read_events", "run", "verify", "verify_pack"]


def utc(deadline):
    return datetime.fromtimestamp(deadline, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
