"""Build-time distribution policy (R7, AMO-11).

The public source build never requires a license and trusts no production
key. A packaged release replaces this module during the release build: it
sets ``REQUIRE_LICENSE = True`` and lists the seller's Ed25519 *public* keys.
Private keys never live in this repository.
"""

from __future__ import annotations

# "source" (this repository), "release" (packaged sale build).
BUILD_CHANNEL = "source"

# When True, every processing command checks the installed license first.
REQUIRE_LICENSE = False

# key_id -> base64 Ed25519 public key (32 bytes). Empty in the public source build.
TRUSTED_LICENSE_KEYS: dict[str, str] = {}

# Only a source build accepts a locally generated sandbox keyring (purchase
# simulator) named by VEA_LICENSE_SANDBOX_KEYRING. A release build ignores it.
ALLOW_SANDBOX_KEYRING = BUILD_CHANNEL == "source"
