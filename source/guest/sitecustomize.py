"""Auto-install win_native_compat in every child Python process via PYTHONPATH."""
from __future__ import annotations

import os

if os.name == 'nt':
    import win_native_compat
    win_native_compat.install()
