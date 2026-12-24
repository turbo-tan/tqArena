"""How often somebody may guess a password. Nobody can close the sign-in for everybody else.

Wrong passwords count for an address, and for an address together with a name. Behind a proxy or a published Docker port many
people share one address, so somebody could use up the tries of all of them. A browser that has signed in before therefore
carries a cookie for its name and has tries of its own, whatever happens at the address. The cookie signs nobody in.

The address is the one uvicorn gives: it reads X-Forwarded-For only from this computer, or from the proxies named in
FORWARDED_ALLOW_IPS (docs/production.md).
"""
import hashlib
import hmac
import secrets
import time

WINDOW, PER_ADDRESS, PER_NAME, MOST = 60, 20, 5, 1024
COOKIE, COOKIE_SECONDS = "arena_known", 365 * 24 * 3600


def folded(name):
    return str(name or "").casefold()[:80]


class LoginLimits:
    def __init__(self, store=None, clock=time.monotonic):
        self.store, self.clock, self.failures = store, clock, {}

    def secret(self):
        """Kept with the accounts, so that a browser is still known after a restart."""
        store = self.store()
        store.control_put_if_absent("auth", "known_browsers", {"secret": secrets.token_hex(32)})
        return bytes.fromhex(store.control_get("auth", "known_browsers")["secret"])

    def sign(self, browser, name):
        return hmac.new(self.secret(), f"{browser}\0{folded(name)}".encode(), hashlib.sha256).hexdigest()

    def cookie(self, name):
        browser = secrets.token_hex(16)
        return browser + "." + self.sign(browser, name)

    def browser(self, cookie, name):
        """The id in the cookie, when this browser has signed in with this name before."""
        browser, _, signature = (cookie or "").partition(".")
        return browser if signature and hmac.compare_digest(signature.encode(), self.sign(browser, name).encode()) else None

    def keys(self, address, name, browser=None):
        return [(("browser", browser), PER_NAME)] if browser else [(("address", address), PER_ADDRESS), (("name", address, folded(name)), PER_NAME)]

    def blocked(self, keys):
        now = self.clock()
        for key in [k for k, (_, until) in self.failures.items() if until <= now]:
            del self.failures[key]
        return any(self.failures.get(key, (0, 0))[0] >= most for key, most in keys)

    def failed(self, keys):
        for key, _ in keys:
            count, until = self.failures.get(key, (0, self.clock() + WINDOW))
            if key not in self.failures and len(self.failures) >= MOST:  # full: the oldest makes room, nobody is turned away
                del self.failures[min(self.failures, key=lambda k: self.failures[k][1])]
            self.failures[key] = (count + 1, until)

    def succeeded(self, keys):
        self.failures.pop(keys[-1][0], None)
