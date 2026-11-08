"""Make the key that signs push notifications. Run it once and put the line it prints in .env.

  .venv/Scripts/python scripts/make_vapid.py

Keep the key: browsers that turned reminders on are tied to it, and a new key means they
have to turn them on again.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from channels.push import new_private_key  # noqa: E402

if __name__ == "__main__":
    print("VAPID_PRIVATE_KEY=" + new_private_key())
    print("VAPID_SUBJECT=mailto:you@your-domain.example")
