"""Single-owner password-derived configuration encryption and session access."""
import base64
import copy
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

SESSION_SECONDS = 8 * 3600


class VaultUnavailable(PermissionError):
    """The protected configuration is missing or unreadable: refuse everything, never fall back to an open Arena."""


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.arena-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(value, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class CredentialVault:
    def __init__(self, path):
        self.path = Path(path)
        self._cipher = None
        self._sessions = {}
        self._service_unlock = False
        self._seen = False  # this process has seen a vault here: a missing file is a fault, not a fresh install
        self._guard = threading.RLock()

    def envelope(self):
        try:
            value = json.loads(self.path.read_text())
        except FileNotFoundError:
            value = {}
        except (OSError, ValueError) as exc:
            raise VaultUnavailable(f'{self.path.name} cannot be read; restore it from a backup') from exc
        if not isinstance(value, dict):
            raise VaultUnavailable(f'{self.path.name} is not a configuration object; restore it from a backup')
        if value.get('_arena_vault') == 1:
            self._seen = True
        elif self._seen:
            raise VaultUnavailable(f'The encrypted {self.path.name} is gone; restore it from a backup')
        return value

    @property
    def configured(self):
        return self.envelope().get('_arena_vault') == 1

    @property
    def unlocked(self):
        return self._cipher is not None

    def load(self, default):
        with self._guard:
            value = self.envelope() or copy.deepcopy(default)
            if value.get('_arena_vault') != 1:
                return value
            if self._cipher is None:
                raise PermissionError('Credential vault is locked')
            return json.loads(self._cipher.decrypt(value['ciphertext'].encode()))

    def save(self, config):
        with self._guard:
            value = self.envelope()
            if value.get('_arena_vault') == 1:
                if self._cipher is None:
                    raise PermissionError('Credential vault is locked')
                value['ciphertext'] = self._cipher.encrypt(json.dumps(config).encode()).decode()
                atomic_json(self.path, value)
            else:
                atomic_json(self.path, config)

    @staticmethod
    def derive(username, password, salt):
        if not isinstance(password, str) or not 1 <= len(password) <= 1024:
            raise ValueError('Invalid username or password')
        if not isinstance(username, str) or not 1 <= len(username) <= 80 or len(salt) != 16:
            raise ValueError('Invalid username or password')
        kdf = Scrypt(salt=salt, length=32, n=131072, r=8, p=1)
        key = kdf.derive((username + '\0' + password).encode())
        return Fernet(base64.urlsafe_b64encode(key))

    def _session(self):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self._sessions[hashlib.sha256(token.encode()).hexdigest()] = {'expires': time.monotonic() + SESSION_SECONDS, 'csrf': csrf}
        return token, csrf

    def setup(self, username, password, default):
        with self._guard:
            if self.configured:
                raise ValueError('Credential vault is already configured')
            if not isinstance(username, str) or not 3 <= len(username.strip()) <= 80:
                raise ValueError('Username must be 3-80 characters')
            username = username.strip()
            if not isinstance(password, str) or not 12 <= len(password) <= 1024:
                raise ValueError('Password must be at least 12 characters')
            salt = os.urandom(16)
            cipher = self.derive(username, password, salt)
            config = self.load(default)
            envelope = {'_arena_vault': 1, 'username': username, 'salt': base64.b64encode(salt).decode(), 'kdf': 'scrypt-131072-8-1', 'ciphertext': cipher.encrypt(json.dumps(config).encode()).decode()}
            atomic_json(self.path, envelope)
            self._seen = True
            self._cipher = cipher
            return self._session()

    def login(self, username, password):
        with self._guard:
            value = self.envelope()
            if value.get('_arena_vault') != 1:
                raise ValueError('Set up a credential vault first')
            try:
                cipher = self.derive(username, password, base64.b64decode(value['salt'], validate=True))
                cipher.decrypt(value['ciphertext'].encode())
                if not hmac.compare_digest(username.encode(), value['username'].encode()):
                    raise ValueError('Invalid username or password')
            except (InvalidToken, ValueError, TypeError, KeyError) as exc:
                raise ValueError('Invalid username or password') from exc
            self._cipher = cipher
            return self._session()

    def session(self, token):
        with self._guard:
            now = time.monotonic()
            self._sessions = {k: v for k, v in self._sessions.items() if v['expires'] > now}
            if not self._sessions and not self._service_unlock:
                self._cipher = None
            key = hashlib.sha256((token or '').encode()).hexdigest()
            return self._sessions.get(key)

    def check_owner_password(self, password):
        with self._guard:
            value=self.envelope()
            try:
                cipher=self.derive(value['username'],password,base64.b64decode(value['salt'],validate=True))
                cipher.decrypt(value['ciphertext'].encode())
            except (InvalidToken,ValueError,TypeError,KeyError) as exc:
                raise ValueError('Invalid password') from exc

    def encrypt_record(self, value):
        with self._guard:
            if self._cipher is None:raise PermissionError('Credential vault is locked')
            return self._cipher.encrypt(json.dumps(value,allow_nan=False).encode()).decode()

    def decrypt_record(self, token):
        with self._guard:
            if self._cipher is None:raise PermissionError('Credential vault is locked')
            try:return json.loads(self._cipher.decrypt(token.encode()))
            except (InvalidToken,ValueError,TypeError) as exc:raise ValueError('Security record cannot be opened') from exc

    def revoke_identity_sessions(self, identity, keep_token=''):
        with self._guard:
            keep=hashlib.sha256(keep_token.encode()).hexdigest() if keep_token else None
            self._sessions={k:v for k,v in self._sessions.items() if (v.get('team_user') or 'owner')!=identity or k==keep}
            if not self._sessions and not self._service_unlock:self._cipher=None

    def set_service_unlock(self, enabled):
        with self._guard:
            self._service_unlock = bool(enabled)
            if not enabled and not self._sessions:self._cipher = None

    def issue_team_session(self, user_id):
        with self._guard:
            if self._cipher is None:raise PermissionError('Credential vault is locked')
            token,csrf=self._session()
            self._sessions[hashlib.sha256(token.encode()).hexdigest()]['team_user']=user_id
            return token,csrf

    def revoke_session(self, token):
        with self._guard:
            self._sessions.pop(hashlib.sha256(token.encode()).hexdigest(),None)
            if not self._sessions and not self._service_unlock:self._cipher=None

    def revoke_user_sessions(self, user_id):
        with self._guard:
            self._sessions={k:v for k,v in self._sessions.items() if v.get('team_user')!=user_id}
            if not self._sessions and not self._service_unlock:self._cipher=None

    def lock(self):
        with self._guard:
            self._service_unlock=False
            self._sessions.clear()
            self._cipher = None
