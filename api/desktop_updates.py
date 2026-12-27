"""New releases for the Linux Syntext without Docker, as `./syntext autoupdate` is with it.

    syntext update              install a newer release now, if there is one (--retry: one that failed)
    syntext autoupdate on|off   look every 5 minutes; for a server, so it needs `syntext service on`

Every release's installer is put in Syntext's public registry (ghcr.io, beside the
Docker image) once it has passed desktop/check.py: .github/workflows/linux.yml. The
registry says which commit it holds and gives its SHA-256, and nothing is run that
does not match it. The server asks; nothing reaches in, so no port is open.

Installing is the installer's own work. It unpacks beside the running version, stops
that, and starts the new one, which backs up the database before changing it. If that
one does not start, or does not answer in time, api/desktop.py puts the one before
back with its data and notes which release failed, and that one is not tried again
until there is a newer.
"""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from api.desktop import CODE, UNIT, Settings, data_folder, installers, say, version

REGISTRY = "https://ghcr.io"
NAME, TAG = "sarsue/syntextai", "linux"
COMMIT = "org.opencontainers.image.revision"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
TIMER = UNIT.with_name("syntext-update.timer")
WORK = UNIT.with_name("syntext-update.service")


def _ask(path: str, token: str = "", **headers: str) -> Any:
    registry = os.getenv("SYNTEXT_REGISTRY") or REGISTRY        # another one: desktop/check.py, or a company's own
    request = urllib.request.Request(registry + path, headers=headers)
    if token:       # not sent on to the storage the registry points to, which refuses it
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(request, timeout=60)


def newest() -> Tuple[str, Dict[str, Any], str]:
    """The newest release's commit, its installer {digest, size}, and the pass to fetch it with."""
    with _ask("/token?" + urllib.parse.urlencode({"scope": f"repository:{NAME}:pull"})) as reply:
        token = json.load(reply)["token"]
    with _ask(f"/v2/{NAME}/manifests/{TAG}", token, Accept=MANIFEST) as reply:
        manifest = json.load(reply)
    return manifest["annotations"][COMMIT], manifest["layers"][0], token


def fetch(layer: Dict[str, Any], token: str, folder: Path) -> Path:
    """The installer, whole and checked. One cut short goes on from where it was."""
    folder.mkdir(parents=True, exist_ok=True)
    digest = layer["digest"].removeprefix("sha256:")
    part, done = folder / f"{digest}.part", folder / "Syntext-linux.run"
    for old in folder.glob("*.part"):
        if old != part:
            old.unlink()
    had = part.stat().st_size if part.exists() else 0
    if had < layer["size"]:
        with _ask(f"/v2/{NAME}/blobs/{layer['digest']}", token, **({"Range": f"bytes={had}-"} if had else {})) as reply:
            with open(part, "ab" if reply.status == 206 else "wb") as out:
                while piece := reply.read(1 << 20):
                    out.write(piece)
    if part.stat().st_size < layer["size"]:
        raise RuntimeError("The download was cut short. It goes on from there the next time.")
    with open(part, "rb") as whole:
        found = hashlib.file_digest(whole, "sha256").hexdigest()
    if found != digest:
        part.unlink()
        raise RuntimeError("The download is damaged, so it was not used. It starts again the next time.")
    os.replace(part, done)
    return done


def update(quiet: bool = False, again: bool = False) -> int:
    if CODE != (installers().parent / "program").resolve():
        say("This Syntext was not installed by its installer, so it cannot update itself.")
        return 1
    waiting = installers() / "next"
    waiting.mkdir(parents=True, exist_ok=True)
    lock = open(waiting / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        say("Another update is already running.")
        return 0
    try:
        commit, layer, token = newest()
    except (urllib.error.URLError, TimeoutError) as error:
        raise RuntimeError(f"Could not ask for a newer release: {error}") from None
    if commit == version():
        (waiting / "Syntext-linux.run").unlink(missing_ok=True)     # the one this came from; it keeps its own copy
        if not quiet:
            say(f"Up to date: {commit[:7]}")
        return 0
    if (data_folder() / "go-back").exists():
        say("The version before is being put back. Try again in a few minutes.")
        return 0
    if commit == Settings(data_folder()).values.get("failed") and not again:
        if not quiet:
            say(f"{commit[:7]} did not start here and was replaced by the version before. Waiting for a newer one. "
                "To try it again: syntext update --retry")
        return 0
    say(f"{time.strftime('%Y-%m-%d %H:%M:%S')} Updating {version()[:7]} to {commit[:7]}, {layer['size'] >> 20} MB.")
    try:
        installer = fetch(layer, token, waiting)
    except (urllib.error.URLError, TimeoutError) as error:
        raise RuntimeError(f"The download stopped: {error}. It goes on from there the next time.") from None
    os.set_inheritable(lock.fileno(), True)         # held until the installer ends
    # In this program's place: the installer replaces the Python this runs on.
    sys.stdout.flush()
    os.execvp("sh", ["sh", str(installer)])


def automatic(on: bool, tell: bool = False) -> int:
    def systemctl(*words: str) -> int:
        return subprocess.run(["systemctl", "--user", *words]).returncode

    if not on:
        if TIMER.exists():
            systemctl("disable", "--now", TIMER.name)
            TIMER.unlink()
            WORK.unlink(missing_ok=True)
            systemctl("daemon-reload")
        if tell:
            say("Syntext no longer updates itself.")
        return 0
    if not UNIT.exists():
        say("This is for a Syntext that runs in the background. First: syntext service on")
        return 1
    kept = "".join(f'Environment="{name}={os.environ[name]}"\n' for name in ("SYNTEXT_DATA", "SYNTEXT_REGISTRY") if os.getenv(name))
    WORK.write_text(f"""[Unit]
Description=Syntext: install a newer release

[Service]
Type=oneshot
WorkingDirectory={installers().parent}
ExecStart="{Path.home()}/.local/bin/syntext" update --quiet
{kept}TimeoutStartSec=2h
""", "utf-8")
    TIMER.write_text("""[Unit]
Description=Syntext: look for a newer release every 5 minutes

[Timer]
OnActiveSec=1min
OnUnitInactiveSec=5min

[Install]
WantedBy=timers.target
""", "utf-8")
    if systemctl("daemon-reload") or systemctl("enable", "--now", TIMER.name):
        say("The timer could not be started.")
        return 1
    say("Syntext looks for a newer release every 5 minutes and installs it. What it did: "
        "journalctl --user -u syntext-update. To stop: syntext autoupdate off")
    return 0
