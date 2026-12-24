# Production deployment

Arena is a single-owner application. Run one worker per data directory: DuckDB
has one writer. Keep the data volume private, back it up, and terminate HTTPS at
a trusted reverse proxy for remote access. Set the proxy request limit to 24 MiB,
keep WebSocket forwarding enabled, and disable response buffering for streams.
Do not expose the unauthenticated development mode on an untrusted network.

## Native installation

```sh
umask 077
uv sync --locked
TQ_ARENA_DATA_DIR=/path/to/private/data uv run --no-sync tqarena --init-vault
TQ_ARENA_DATA_DIR=/path/to/private/data uv run --no-sync tqarena --production --host 127.0.0.1 --port 7860
```

Initialization prompts locally for username/password and encrypts configuration
using a password-derived key. The password needs at least 12 characters.
Existing configuration is preserved. Production startup fails if no vault exists,
and files it creates are readable by your account only. The browser prompts for login after every
restart. Sessions expire after eight hours. Locking is rejected while chat/Room
work is active; expired or revoked sessions close their WebSockets. API writes
require a session CSRF token; browser cross-origin writes and sockets are rejected.
HTTP health is public; history, profiles and rooms require login. The password
cannot be recovered: keep a secure configuration backup and recovery procedure.
If `config.json` is lost or damaged while Arena runs, every request is refused
(HTTP 503) until you put the file back from a backup.

Starting without `--production` on a data directory that has no vault opens Arena
without a login. It then answers only at localhost, IP addresses and local names
(`box`, `box.local`, `box.lan`), so that a web page cannot reach it under its own
name. Add other names with `TQ_ARENA_ALLOWED_HOSTS=arena.example.com,other.example.com`.

Without a sign-in, other computers can chat but not change the settings, make keys, open project folders or run code.
For those, open tqArena at localhost on the computer where it runs, or sign in as the owner. The same holds for
`--no-login`. A container counts as another computer: make its vault with `--init-vault` as shown below.

### Start at boot (Linux)

Save as `~/.config/systemd/user/tq-arena.service`, with your own paths:

```ini
[Unit]
Description=tqArena

[Service]
WorkingDirectory=%h/tqArena
Environment=TQ_ARENA_DATA_DIR=%h/tqarena-data
ExecStart=%h/tqArena/.venv/bin/tqarena --production --host 127.0.0.1 --port 7860
Restart=on-failure
UMask=0077

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now tq-arena
loginctl enable-linger "$USER"      # keep it running without a desktop login
```

After a restart, sign in once in the browser: until then the vault is locked.

### Older processors

The numpy that Arena installs needs SSE4.2 (x86-64-v2). On older 64-bit
processors, such as AMD Phenom II, Arena stops at startup and says so. Replace
numpy in this installation only, and start with `--no-sync` so uv keeps it:

```sh
uv sync --locked
uv pip install 'numpy==2.3.5'
uv run --no-sync tqarena --production --host 127.0.0.1 --port 7860
```

Repeat the second line after each upgrade. The `Start-Arena` launchers and the
Docker image restore the newer numpy, so do not use them on such a machine.

## HTTPS without a proxy

On a home network with your own certificate, Arena can serve https itself:

```sh
tqarena --production --host 192.0.2.10 --port 7860 --tls-cert arena.pem --tls-key arena.key
```

## HTTPS reverse proxy

Keep Arena on loopback and let the proxy listen on the network. The proxy must
pass the original `Host`, forward WebSockets, not buffer responses, and accept
24 MiB uploads. Caddy needs only:

```text
arena.example.com {
    request_body {
        max_size 24MiB
    }
    reverse_proxy 127.0.0.1:7860
}
```

nginx:

```nginx
map $http_upgrade $connection_upgrade { default upgrade; "" close; }

server {
    listen 443 ssl;
    server_name arena.example.com;
    ssl_certificate     /etc/ssl/arena.crt;
    ssl_certificate_key /etc/ssl/arena.key;
    client_max_body_size 24m;

    location / {
        proxy_pass http://127.0.0.1:7860;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_buffering off;
        proxy_read_timeout 900s;
    }
}
```

Wrong passwords count for each address. tqArena reads the address of a visitor from `X-Forwarded-For` only when the
request comes from this computer (127.0.0.1). For a proxy at another address, or in front of a container, name that
address: `FORWARDED_ALLOW_IPS=172.18.0.1`. Never use `*`: then everybody can write an address of their choice. Without
this setting all visitors behind that proxy share one address and its number of tries; a browser that signed in before
keeps tries of its own.

"Cross-origin writes are not allowed" at sign-in means the proxy changed `Host`.
Notebooks run code on the Arena host as the Arena account. The signed-in owner can
use them through the proxy; member and viewer accounts cannot.

## Docker

```sh
docker compose build
docker compose run --rm -it --entrypoint python arena -m tq_arena.server --init-vault
docker compose up -d --wait
```

The image runs as UID/GID 10001 and requires authentication by default. The
compose file binds only to localhost and uses a named data volume. Development
containers can explicitly opt out with `TQ_ARENA_REQUIRE_AUTH=0` and
`--allow-unauthenticated`; this is not a
production setting. Initialization/login are interactive; do not bake passwords,
API keys or CLI login files into an image. No image publishing is required.
The CLI binaries and subscription logins are not included in the image.

## Fresh Claude/Codex/Max connections

Use the separately packaged `tq-arena-bridge` on the host that already has the CLI
logins. Copy [the configuration example](deployment/provider-bridge.example.json)
outside the checkout, choose models your accounts can access, and reference
secrets through environment variables or owner-readable files. A JSON credential
file can be referenced with `{"file":"/private/provider.json","path":["provider","key"]}`.
The bridge never writes credential values or accepts configuration over HTTP.

```sh
uv run --no-sync tq-arena-bridge --config /private/bridge.json --port 17863
```

It binds to loopback only. Each connection requires the Bearer token referenced
by `auth`, including model discovery. Use a long random token. For an Arena on a
different machine, use an SSH tunnel with loopback listeners at both ends. Both
hosts must remain running. Supervise the bridge and tunnel with a process manager;
restart only those named services, never existing Claude/Codex agent sessions.

Container loopback is separate from the host. On Linux, an Arena container can
use `--network host` and `--host 127.0.0.1 --port 7860` to reach a host-loopback
SSH tunnel while keeping its UI private to the host. The default Compose network
does not provide access to a host-loopback bridge. For other platforms use an
SSH sidecar on a private container network. Store the bridge token in Arena's
encrypted vault, or mount a secret file readable by UID 10001; a host file owned
by a different UID with mode 0600 is not automatically readable in the container.
Never mount your complete CLI home/auth directory into Arena.

Configure an Arena engine as OpenAI-compatible, using the loopback bridge URL,
e.g. `http://127.0.0.1:17863/codex/v1`. The API key can reference a private token
file through `api_key_ref` instead of copying it into configuration. Set
`metrics_mode` to `usage_only` for CLI/buffered providers: token usage and client
TTFT remain available, but decode/prefill rates are deliberately unavailable.

The bridge offers text-only fresh conversations; no shell, file, MCP or agent
tools are offered. It does not attach to existing agent sessions. Only explicitly
configured model IDs are accepted. Each provider serializes requests, has at most
eight pending requests and a configured 5-600 second deadline (including queue
wait). Oversized bodies/output are rejected. A disconnected client terminates
its CLI child process. No generic automatic retry can duplicate a paid call.
Codex's CLI adapter does not enforce the API `max_tokens` field as a billing cap;
use short requests and the hard timeout. Claude CLI supports fewer sampling
controls than an API connection and rejects unsupported overrides.

## Room operational limits

Rooms checkpoint output every half-second (including the first fragment), so an
abrupt process failure preserves a partial reply and marks it interrupted on
restart. Final transcript, run metrics, cursor and echo decision commit together.
An interrupted/failed response is displayed but not replayed as a successful
assistant answer. One request freezes its profiles/engine settings until finished.

Eight rooms can run concurrently; each room accepts at most 12 participants and
16 subscribers. Speaker and follow-up budgets still apply, and engine calls go
through per-engine admission (slots from `parallel` or the engine's slot report,
else one at a time). Set the same `host_gpu` value on engines that share a GPU;
without it only equal endpoint URLs share a queue, not different ports on one card.
A reply has a 128,000-character output bound. The prompt takes a
250,000-character suffix with an explicit omission notice for older messages.
A new message whose text and expanded text attachments exceed that budget is
rejected with HTTP 413 before it is stored or sent; the browser keeps its draft.
Older oversized latest turns fail explicitly rather than sending an empty thread.
This is a character budget, not a tokenizer-measured context guarantee. Rooms stop accepting new turns
at 2,000 messages or 2,000,000 transcript characters; create a new room then.
Automatic summaries, semantic routing and model bids are not part of this release.

## Release checks

```sh
uv sync --locked --group test
uv run --no-sync python -m pytest -m 'not e2e and not live' -q
uv run --no-sync python -m playwright install chromium firefox webkit
uv run --no-sync python -m pytest -m 'e2e and not live' -q
ARENA_BROWSER=firefox uv run --no-sync python -m pytest -m 'e2e and critical and not live' -q
ARENA_BROWSER=webkit uv run --no-sync python -m pytest -m 'e2e and critical and not live' -q
python3 scripts/docker-smoke.py --image tqarena:local
```

Never run tests against the real data directory. CI uses the locked test
dependency group, runs browser workflows and builds/smokes a local image; it does
not publish images.

## Backup, restore and upgrade

Stop Arena, then copy the whole data directory. It holds the encrypted
configuration, the DuckDB history and its WAL file, `model_profiles.json`,
attachments, documents, notebooks and member accounts.

```sh
umask 077                           # the history in the archive is not encrypted
tar czf arena-backup.tgz -C /path/to/private/data .
```

With Docker:

```sh
docker compose stop
docker compose run --rm --no-deps -T --entrypoint tar arena cz -C /data . > arena-backup.tgz
docker compose up -d --wait
```

To restore, unpack into a new, empty directory (or volume), start Arena on it and
check that sign-in and history work before you replace an installation. The
password is the one that was valid when the backup was made.

```sh
mkdir -m 700 /path/to/restored && tar xzf arena-backup.tgz -C /path/to/restored
```

With Docker, a different project name gives a new, empty volume:

```sh
docker compose stop
docker compose -p arena-restored run --rm --no-deps -T --entrypoint tar arena xz -C /data < arena-backup.tgz
docker compose -p arena-restored up -d --wait
```

To upgrade, make a backup, replace the source or rebuild the image, run
`uv sync --locked`, and start. Databases from earlier versions are converted at the
first start; an older Arena may not open them afterwards, so keep the backup and
the previous version for a rollback. One Arena can use a data directory at a time;
a second one stops with a message.
