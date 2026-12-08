"""
buffett_watchlist.py - watchlist storage + "fell into buy zone" alerts.

A stock triggers an alert when its price drops to/below its BUY-BELOW price
(or your own target price, if you set one) AND its business quality is not 'Weak'.
You are alerted only when a stock ENTERS the zone, not every day it stays there.
"""
import base64
import json
import os
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

import buffett_core as bc

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("WL_DIR", HERE)          # where watchlist/state files live
WL_FILE = os.path.join(BASE, "watchlist.json")
STATE_FILE = os.path.join(BASE, "alert_state.json")
CONF_FILE = os.path.join(HERE, "alert_config.json")

CONF_TEMPLATE = {
    "desktop_popup": True,
    "telegram": {"enabled": False, "bot_token": "", "chat_id": ""},
    "email": {"enabled": False, "smtp_host": "smtp.gmail.com", "smtp_port": 465,
              "user": "you@gmail.com", "app_password": "", "to": "you@gmail.com"},
}


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


# ---------------------------------------------------------------- watchlist storage
# Local mode : watchlist.json next to the app (PC use).
# Cloud mode : set WL_GITHUB_TOKEN + WL_GITHUB_REPO (e.g. "me/buffett-data") and the list is kept
#              in that private GitHub repo, so it survives restarts and feeds the daily alert job.
def _gh():
    tok, repo = os.environ.get("WL_GITHUB_TOKEN"), os.environ.get("WL_GITHUB_REPO")
    return (tok, repo) if tok and repo else None


def storage_mode():
    return "github" if _gh() else "local"


def _gh_call(method, payload=None, path="contents/watchlist.json"):
    tok, repo = _gh()
    url = f"https://api.github.com/repos/{repo}" + (f"/{path}" if path else "")
    req = urllib.request.Request(
        url, method=method, data=json.dumps(payload).encode() if payload else None,
        headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                 "User-Agent": "buffett-scanner", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def load_watchlist(strict=False):
    """strict=True raises on any read problem, so we never overwrite a good list with an empty one."""
    if _gh():
        try:
            r = _gh_call("GET")
            return json.loads(base64.b64decode(r["content"]).decode())
        except urllib.error.HTTPError as e:
            if e.code == 404:          # file simply not created yet
                return []
            if strict:
                raise
            return []
        except Exception:
            if strict:
                raise
            return []
    return _load(WL_FILE, [])


def save_watchlist(items):
    if _gh():
        sha = None
        try:
            sha = _gh_call("GET").get("sha")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        body = {"message": "update watchlist",
                "content": base64.b64encode(json.dumps(items, indent=2).encode()).decode()}
        if sha:
            body["sha"] = sha
        _gh_call("PUT", body)
    else:
        _save(WL_FILE, items)


def add(symbol, target=None):
    symbol = bc.normalize_symbol(symbol)
    items = [i for i in load_watchlist(strict=True) if i["symbol"] != symbol]
    items.append({"symbol": symbol, "target": float(target) if target else None})
    save_watchlist(items)


def remove(symbol):
    save_watchlist([i for i in load_watchlist(strict=True) if i["symbol"] != symbol])


def restore(items):
    """Merge a backup list into the current watchlist. Returns how many entries were restored."""
    cur = {i["symbol"]: i for i in load_watchlist(strict=True)}
    n = 0
    for it in items:
        if isinstance(it, dict) and it.get("symbol"):
            sym = bc.normalize_symbol(str(it["symbol"]))
            tgt = it.get("target")
            cur[sym] = {"symbol": sym, "target": float(tgt) if tgt else None}
            n += 1
    save_watchlist(list(cur.values()))
    return n


def storage_check():
    """-> (mode, ok, plain-English message)"""
    if not _gh():
        return ("local", False, "The watchlist is NOT connected to permanent storage, so it is erased every time the app "
                                "restarts, sleeps or is rebooted. Connect it to GitHub (steps below) to keep it.")
    repo = os.environ.get("WL_GITHUB_REPO")
    try:
        r = _gh_call("GET", path="")
        perms = r.get("permissions")
        if perms is not None and not perms.get("push"):
            return ("github", False, f"Connected to {repo}, but the token is READ-ONLY. Create a token with "
                                     "'Contents: Read and write'.")
        warn = " ⚠️ That repository is PUBLIC, so anyone can see your watchlist. Make it private." if r.get("private") is False else ""
        return ("github", True, f"Connected. Your watchlist is saved permanently in {repo}." + warn)
    except urllib.error.HTTPError as e:
        why = {401: "GitHub rejected the token (wrong, expired or copied with a space). Create a new one.",
               403: "The token is not allowed to use that repository.",
               404: f"Repository '{repo}' was not found, or the token was not given access to it. "
                    "Check the name is exactly username/buffett-data."}.get(e.code, f"GitHub returned error {e.code}.")
        return ("github", False, why)
    except Exception as e:
        return ("github", False, f"Could not reach GitHub: {e}")


# ---------------------------------------------------------------- checking
def check(items=None, cfg=None, fetcher=None):
    items = load_watchlist() if items is None else items
    fetcher = fetcher or bc.fetch
    out = []
    for it in items:
        sym = it["symbol"]
        try:
            r = bc.analyze(sym, fetcher(sym), cfg)
        except Exception as e:
            out.append(dict(symbol=sym, name=sym, error=str(e), in_zone=False))
            continue
        if not r:
            out.append(dict(symbol=sym, name=sym, error="not enough data", in_zone=False))
            continue
        trigger = it.get("target") or r["buy_below"]
        in_zone = bool(r["tier"] != "Weak" and r["fair"] > 0 and r["price"] <= trigger)
        out.append(dict(symbol=sym, name=r["name"], price=r["price"], fair=r["fair"],
                        buy_below=r["buy_below"], target=it.get("target"), trigger=trigger,
                        quality=r["quality"], tier=r["tier"], verdict=r["verdict"], in_zone=in_zone))
    return out


# ---------------------------------------------------------------- notifications
def _text(hit):
    return (f"🟢 {hit['name']} entered your BUY ZONE\n"
            f"Price ₹{hit['price']:,.0f} ≤ trigger ₹{hit['trigger']:,.0f} "
            f"(fair value ₹{hit['fair']:,.0f}, quality {hit['quality']}/100 {hit['tier']})")


def notify(hits):
    if not hits:
        return []
    conf = _load(CONF_FILE, CONF_TEMPLATE)
    body = "\n\n".join(_text(h) for h in hits)
    sent = []
    if conf.get("desktop_popup"):
        try:
            from plyer import notification
            notification.notify(title="Buffett Scanner: buy zone", message=body[:250], timeout=15)
            sent.append("desktop")
        except Exception:
            pass
    t = dict(conf.get("telegram", {}))
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        t.update(enabled=True, bot_token=os.environ["TELEGRAM_BOT_TOKEN"], chat_id=os.environ["TELEGRAM_CHAT_ID"])
    if t.get("enabled") and t.get("bot_token") and t.get("chat_id"):
        try:
            url = f"https://api.telegram.org/bot{t['bot_token']}/sendMessage"
            data = urllib.parse.urlencode({"chat_id": t["chat_id"], "text": body}).encode()
            urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20)
            sent.append("telegram")
        except Exception as e:
            print("Telegram failed:", e)
    m = conf.get("email", {})
    if m.get("enabled") and m.get("app_password"):
        try:
            msg = EmailMessage()
            msg["Subject"] = f"Buffett Scanner: {len(hits)} stock(s) in buy zone"
            msg["From"], msg["To"] = m["user"], m["to"]
            msg.set_content(body)
            with smtplib.SMTP_SSL(m["smtp_host"], int(m["smtp_port"]), context=ssl.create_default_context()) as s:
                s.login(m["user"], m["app_password"])
                s.send_message(msg)
            sent.append("email")
        except Exception as e:
            print("Email failed:", e)
    return sent


def run_and_alert(cfg=None, fetcher=None):
    """Check everything; alert only for stocks that newly entered the zone."""
    status = check(cfg=cfg, fetcher=fetcher)
    prev = _load(STATE_FILE, {})
    new_hits = [s for s in status if s["in_zone"] and not prev.get(s["symbol"])]
    sent = notify(new_hits)
    _save(STATE_FILE, {s["symbol"]: s["in_zone"] for s in status})
    return status, new_hits, sent
