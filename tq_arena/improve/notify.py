"""Out-notices to the owner's Telegram chat. The bot token and chat id come from environment variables named in
settings ([notify] token_env / chat_env); nothing secret is written to a file or a log. Failures never stop a job."""
import os

import httpx


def telegram(text, notify, client=None):
    if not notify or not notify.get("telegram"):
        return False
    token = os.environ.get(notify.get("token_env", "TELEGRAM_BOT_TOKEN"), "")
    chat = os.environ.get(notify.get("chat_env", "TELEGRAM_HOME_CHANNEL"), "")
    if not token or not chat:
        return False
    try:
        r = (client or httpx.Client(timeout=20)).post(f"https://api.telegram.org/bot{token}/sendMessage",
                                                      json={"chat_id": chat, "text": text[:4000],
                                                            "disable_web_page_preview": True})
        return r.status_code == 200
    except Exception:  # the exception text can carry the URL, which holds the token: say nothing
        return False


def round_text(job, rc, row, state):
    """One line per event worth the owner's attention: a kept change, the job finishing, or an error."""
    head = f"tqArena improve [{job.name}]"
    if rc == 1:
        return f"{head}: round failed: {row}"[:600]
    if not row:
        return None
    parts = []
    if row.get("verdict") == "KEPT":
        parts.append(f"round {row['round']} KEPT, score {row['score']:.6g} (baseline {state['baseline']:.6g}), "
                     f"branch {row['branch']}: {row.get('summary', '')[:300]}")
    if rc == 10:
        best = state.get("best", {})
        parts.append(f"finished after {state.get('round')} rounds; best {best.get('score')} (round {best.get('round')}), "
                     f"baseline {state.get('baseline')}")
    return f"{head}: " + " | ".join(parts) if parts else None
