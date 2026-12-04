#!/usr/bin/env bash
# Turn a fresh Ubuntu Server into a Syntext server. Run it once, on the server:
#
#   curl -fsSL https://raw.githubusercontent.com/Sarsue/SynTextAI/develop/scripts/server-setup.sh | sudo bash
#
# What it does, and nothing else:
#   1. Keeps the machine running: ignores the laptop lid, never sleeps.
#   2. Installs Docker (Docker's own install script) and lets your user run it.
#   3. Downloads Syntext into ~/syntext (or updates it if already there).
#   4. Prints the address to reach this machine from another computer.
#
# Safe to run again: every step checks before it changes anything.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "Run it with sudo: curl ... | sudo bash" >&2; exit 1; }
# The person who ran sudo, so Syntext and Docker access belong to them, not root.
USER_NAME="${SUDO_USER:-}"
[ -n "$USER_NAME" ] && [ "$USER_NAME" != "root" ] || { echo "Run it as your own user with sudo, not as root." >&2; exit 1; }
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"

step() { printf '\n==> %s\n' "$*"; }

step "Keeping the machine on: ignore the lid, never sleep"
CONF=/etc/systemd/logind.conf
for key in HandleLidSwitch HandleLidSwitchExternalPower HandleLidSwitchDocked; do
    if grep -qE "^#?${key}=" "$CONF"; then
        sed -i -E "s/^#?${key}=.*/${key}=ignore/" "$CONF"
    else
        echo "${key}=ignore" >> "$CONF"
    fi
done
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1 || true
systemctl restart systemd-logind || true

step "Installing Docker"
if command -v docker >/dev/null 2>&1; then
    echo "Docker is already installed: $(docker --version)"
else
    curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker >/dev/null 2>&1 || true
usermod -aG docker "$USER_NAME"

step "Downloading Syntext into $HOME_DIR/syntext"
command -v git >/dev/null 2>&1 || apt-get install -y git >/dev/null
if [ -d "$HOME_DIR/syntext/.git" ]; then
    sudo -u "$USER_NAME" git -C "$HOME_DIR/syntext" pull --ff-only
else
    sudo -u "$USER_NAME" git clone https://github.com/Sarsue/SynTextAI.git "$HOME_DIR/syntext"
fi

step "Done"
ADDR="$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -1)"
cat <<EOF

This machine is ready.

  Its address on your network:  ${ADDR:-unknown (check the network cable or Wi-Fi)}

From your Mac, connect with:

  ssh ${USER_NAME}@${ADDR:-<address>}

Syntext is in ~/syntext. Sign out and back in (or reconnect over SSH) once, so
you can use Docker without sudo. The laptop can now go back downstairs: lid
closed, plugged in.
EOF
