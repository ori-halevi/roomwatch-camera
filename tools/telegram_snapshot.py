"""Send one photo from the living-room camera to Telegram.

Posts one JPEG from the camera to a Telegram chat through the Bot API, with the
battery voltage and signal in the caption. Handy as a launcher in a Telegram bot,
or from Task Scheduler.

Settings: a .env file with BOT_TOKEN=... and OWNER_CHAT_ID=... Its path is taken
from tools/local_settings.py (git-ignored, BOT_ENV = r"...") if that exists,
otherwise from the TELEGRAM_ENV environment variable, otherwise tools/telegram.env.
The camera address works the same way (CAMERA_HOST, default 192.168.1.170).

"Another photo" button (optional): when the script is started from a launcher menu
of Telegram-windows-command-bot, set LAUNCHER = r"<path of that launcher .lnk>" in
local_settings.py. The photo then carries a button with the same payload as that
launcher's own menu button (ln:run:<id>), so tapping it makes the bot run this
script again. Nothing in the bot has to change. Set LAUNCHERS_DIR too if the
shortcut sits in a subfolder of the launchers folder.

Usage: pythonw tools/telegram_snapshot.py
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

try:  # personal paths, kept out of git
    import local_settings as _local
except ImportError:
    _local = None
CAMERA = "http://" + getattr(_local, "CAMERA_HOST", os.environ.get("CAMERA_HOST", "192.168.1.170"))
BOT_ENV = Path(getattr(_local, "BOT_ENV", os.environ.get("TELEGRAM_ENV", Path(__file__).with_name("telegram.env"))))
# The camera serves one request at a time; while someone watches the live feed a
# snapshot would wait until the feed ends, so give up after this long.
CAPTURE_TIMEOUT = 20
LAUNCHER = getattr(_local, "LAUNCHER", None)
LAUNCHERS_DIR = getattr(_local, "LAUNCHERS_DIR", None)

# Same curve as the dashboard (BATT_CURVE in src/index.html): mV -> %, from voltage, about +-5 %.
BATT_CURVE = [(3400, 0), (3600, 5), (3700, 10), (3740, 20), (3770, 30), (3800, 40), (3830, 50),
              (3870, 60), (3910, 70), (3960, 80), (4020, 90), (4080, 100)]


def battery_percent(mv: int) -> int:
    if mv <= BATT_CURVE[0][0]:
        return 0
    for (m0, p0), (m1, p1) in zip(BATT_CURVE, BATT_CURVE[1:]):
        if mv <= m1:
            return round(p0 + (mv - m0) / (m1 - m0) * (p1 - p0))
    return 100


def again_button() -> str | None:
    """Inline keyboard that re-runs this script through the bot's launcher menu."""
    if not LAUNCHER:
        return None
    lnk = Path(LAUNCHER)
    base = Path(LAUNCHERS_DIR) if LAUNCHERS_DIR else lnk.parent
    try:
        rel = lnk.relative_to(base).as_posix().lower()
    except ValueError:
        return None
    item_id = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]  # the bot's _item_id()
    return json.dumps({"inline_keyboard": [[{"text": "📷 Another photo", "callback_data": f"ln:run:{item_id}"}]]})


def read_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def telegram(token: str, method: str, fields: dict[str, str], photo: bytes | None = None) -> None:
    boundary = uuid.uuid4().hex
    body = b""
    for name, value in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                 f"{value}\r\n").encode()
    if photo is not None:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
                 f"filename=\"living_room.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n").encode()
        body += photo + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    urllib.request.urlopen(request, timeout=30).read()


def caption(status: dict | None) -> str:
    parts = [f"📷 Living room · {datetime.now():%d.%m %H:%M}"]
    if status:
        if status.get("mv"):
            parts.append(f"🔋 {battery_percent(status['mv'])}% ({status['mv'] / 1000:.2f}V)")
        if status.get("rssi"):
            parts.append(f"📶 {status['rssi']} dBm")
    return " · ".join(parts)


def main() -> None:
    env = read_env(BOT_ENV)
    token, chat = env["BOT_TOKEN"], env["OWNER_CHAT_ID"]

    try:
        with urllib.request.urlopen(f"{CAMERA}/api/status", timeout=10) as r:
            status = json.load(r)
    except Exception:
        status = None  # the photo matters more than the caption

    button = again_button()
    extra = {"reply_markup": button} if button else {}

    started = time.monotonic()
    try:
        with urllib.request.urlopen(f"{CAMERA}/capture", timeout=CAPTURE_TIMEOUT) as r:
            photo = r.read()
    except Exception as e:
        # The camera answers 503 while someone watches the live view.
        busy = (isinstance(e, urllib.error.HTTPError) and e.code == 503) or                (time.monotonic() - started >= CAPTURE_TIMEOUT - 1 and status)
        reason = ("someone is watching the live view right now - try again when it closes" if busy
                  else f"camera not reachable ({e.__class__.__name__})")
        telegram(token, "sendMessage", {"chat_id": chat, "text": f"❌ No photo: {reason}", **extra})
        sys.exit(1)

    telegram(token, "sendPhoto", {"chat_id": chat, "caption": caption(status), **extra}, photo)


if __name__ == "__main__":
    main()
