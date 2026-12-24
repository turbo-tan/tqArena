"""Start-up steps of the `tq-arena` command that need no running server. `fail` ends the command with a message."""
import getpass
from pathlib import Path

from .vault import VaultUnavailable


def create_vault(vault, config, folder, fail):
    """--init-vault: ask for the owner's name and password in the terminal."""
    if vault.configured:
        fail(f"{folder} already has a credential vault")
    username = input("Arena username: ").strip()
    password = getpass.getpass("Arena password (at least 12 characters): ")
    if password != getpass.getpass("Confirm password: "):
        fail("Passwords do not match")
    try:
        vault.setup(username, password, config)
    except (ValueError, VaultUnavailable) as exc:
        fail(str(exc))
    print("Credential vault initialized. Sign in through the browser after starting Arena.")


def tls_options(cert, key, fail):
    """--tls-cert / --tls-key as uvicorn options; both or neither."""
    if not cert and not key:
        return {}
    if not (cert and key):
        fail("--tls-cert and --tls-key belong together")
    for name in (cert, key):
        if not Path(name).expanduser().is_file():
            fail(f"No such file: {name}")
    return {"ssl_certfile": str(Path(cert).expanduser()), "ssl_keyfile": str(Path(key).expanduser())}
