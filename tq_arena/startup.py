"""Start-up steps of the `tqarena` command that need no running server. `fail` ends the command with a message."""
import getpass
import json
import socket
from urllib.parse import urlsplit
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


def remember(data, host, port, tls=False):
    """Writes the address of this server into its data folder, so that `tqarena` in a terminal finds it on any port."""
    host = {"0.0.0.0": "127.0.0.1", "::": "[::1]", "::1": "[::1]"}.get(host, host)
    (Path(data) / "address.json").write_text(json.dumps({"url": f"http{'s' if tls else ''}://{host}:{port}"}))


def running(data):
    """The address of the server that uses this data folder, or None when none answers."""
    try:
        url = json.loads((Path(data) / "address.json").read_text())["url"]
        parts = urlsplit(url)
        socket.create_connection((parts.hostname, parts.port), timeout=1).close()
        return url
    except (OSError, ValueError, KeyError, TypeError):
        return None
