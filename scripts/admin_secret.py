"""Make the two secrets the console's sign-in needs, for .env.

    python scripts/admin_secret.py                 # a new ADMIN_TOTP_SECRET and the otpauth link for the authenticator app
    python scripts/admin_secret.py --password      # asks for a password (not shown) and prints its ADMIN_PASSWORD_HASH

Nothing is written anywhere; copy the lines into .env yourself. Keep ADMIN_PASSWORD_HASH rather than
ADMIN_PASSWORD: the plain form is accepted too, but then the password sits in the file.
"""
from __future__ import annotations

import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcp_server.passwords import hash_password  # noqa: E402
from mcp_server.totp import new_secret, otpauth_uri  # noqa: E402

if "--password" in sys.argv:
    first = getpass.getpass("Password (at least 14 characters): ")
    if len(first) < 14:
        sys.exit("Too short. Use a sentence you can remember; length matters more than symbols.")
    if getpass.getpass("Once more: ") != first:
        sys.exit("They differ. Try again.")
    print("ADMIN_PASSWORD_HASH=" + hash_password(first))
else:
    user = os.environ.get("ADMIN_USER", "admin")
    secret = new_secret()
    print("ADMIN_USER=" + user)
    print("ADMIN_TOTP_SECRET=" + secret)
    print()
    print("Add it to your authenticator app by typing the secret, or by making a QR code of this link:")
    print(otpauth_uri(secret, user))
    print()
    print("Then run with --password for the ADMIN_PASSWORD_HASH line.")
