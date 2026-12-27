#!/usr/bin/env bash
# Turn a fresh Ubuntu Server into a Syntext server. Run it once, on the server:
#
#   curl -fsSL https://raw.githubusercontent.com/Sarsue/SynTextAI/develop/scripts/server-setup.sh -o setup.sh
#   sudo bash setup.sh
#
# Download first, then run. Piped straight into `sudo bash` the script cannot
# hear the keyboard (sudo gives it its own terminal and feeds it the pipe), so
# a question hangs forever and Ctrl+C does not reach it. It refuses to run that way.
#
# What it does, and nothing else:
#   1. Keeps the machine running: ignores the laptop lid, never sleeps.
#   2. Wi-Fi: if this machine has Wi-Fi that is not connected yet, asks for the
#      network name and password and connects (needs internet once, through a
#      cable or a phone's USB tethering, to fetch the Wi-Fi software).
#   3. Installs Docker (Docker's own install script) and lets your user run it.
#   4. Downloads Syntext into ~/syntext (or updates it if already there).
#   5. Prints the address to reach this machine from another computer.
#
# With --without-docker, Syntext and what it needs run as ordinary programs of this
# Linux instead (3 and 4 above are skipped):
#
#   sudo bash setup.sh --without-docker
#
#   - Syntext, from Syntext-linux.run in this folder or the newest release, as a
#     service of your user that updates itself.
#   - Asked first: Ollama, for AI models on this machine (its own install script).
#   - Asked first: a Cloudflare Tunnel, so Syntext can be reached from anywhere.
#
# Safe to run again: every step checks before it changes anything.
set -euo pipefail
DOCKER=1
case "${1:-}" in
    "") ;;
    --without-docker) DOCKER=0 ;;
    *) echo "The only option is --without-docker." >&2; exit 2 ;;
esac

if [ ! -t 0 ]; then
    echo "Download it first, then run it, so it can ask you questions:" >&2
    echo "  curl -fsSL https://raw.githubusercontent.com/Sarsue/SynTextAI/develop/scripts/server-setup.sh -o setup.sh" >&2
    echo "  sudo bash setup.sh" >&2
    exit 1
fi
[ "$(id -u)" -eq 0 ] || { echo "Run it with sudo: sudo bash setup.sh" >&2; exit 1; }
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

# Questions are read from the keyboard, not from stdin: under `curl | sudo bash`
# stdin is the script itself.
ask() { local var; printf '%s' "$1" > /dev/tty; IFS= read -r var < /dev/tty; printf '%s' "$var"; }
ask_secret() { local var; printf '%s' "$1" > /dev/tty; IFS= read -rs var < /dev/tty; printf '\n' > /dev/tty; printf '%s' "$var"; }
# A value in double quotes for YAML: escape backslashes, then quotes.
yaml_quote() { local v="${1//\\/\\\\}"; v="${v//\"/\\\"}"; printf '"%s"' "$v"; }

WIFI_IF="$(ip -br link | awk '$1 ~ /^wl/ {print $1; exit}')"
if [ -n "$WIFI_IF" ] && ! ip -4 addr show "$WIFI_IF" | grep -q 'inet '; then
    step "Wi-Fi ($WIFI_IF) is not connected"
    answer="$(ask "Set up Wi-Fi now? [Y/n] ")"
    case "$answer" in
        n|N|no|No) echo "Skipping Wi-Fi." ;;
        *)
            if ! command -v wpa_supplicant >/dev/null 2>&1; then
                echo "Installing the Wi-Fi software..."
                if ! { apt-get update -qq && apt-get install -y -qq wpasupplicant >/dev/null; }; then
                    echo "Could not install the Wi-Fi software: this needs internet once (cable or phone tethering)." >&2
                    exit 1
                fi
            fi
            ssid="$(ask "Wi-Fi network name (exactly, including capitals): ")"
            pass="$(ask_secret "Wi-Fi password (not shown as you type): ")"
            umask 077
            {
                echo "network:"
                echo "  version: 2"
                echo "  wifis:"
                echo "    ${WIFI_IF}:"
                echo "      dhcp4: true"
                echo "      access-points:"
                echo "        $(yaml_quote "$ssid"):"
                echo "          password: $(yaml_quote "$pass")"
            } > /etc/netplan/60-wifi.yaml
            chmod 600 /etc/netplan/60-wifi.yaml
            netplan apply
            echo "Connecting to $ssid..."
            for _ in $(seq 1 30); do
                ip -4 addr show "$WIFI_IF" | grep -q 'inet ' && break
                sleep 1
            done
            if ip -4 addr show "$WIFI_IF" | grep -q 'inet '; then
                echo "Wi-Fi connected: $(ip -4 -o addr show "$WIFI_IF" | awk '{print $4}' | cut -d/ -f1)"
            else
                echo "Wi-Fi did not connect. Check the name and password, then run this script again." >&2
            fi
            ;;
    esac
fi

# --- Without Docker ------------------------------------------------------------
as_user() { sudo -u "$USER_NAME" env XDG_RUNTIME_DIR="/run/user/$(id -u "$USER_NAME")" "$@"; }

install_ollama() {
    curl -fsSL https://ollama.com/install.sh | sh
    # What docker-compose.selfhost.yml sets, for the same reasons.
    mkdir -p /etc/systemd/system/ollama.service.d
    cat > /etc/systemd/system/ollama.service.d/syntext.conf <<'END'
[Service]
Environment=OLLAMA_CONTEXT_LENGTH=8192 OLLAMA_KEEP_ALIVE=24h OLLAMA_MAX_LOADED_MODELS=2 OLLAMA_NUM_PARALLEL=1
END
    systemctl daemon-reload
    systemctl restart ollama
    echo "Ollama answers at http://127.0.0.1:11434/v1. Add a model with: ollama pull <model>"
}

install_tunnel() {
    local token
    token="$(ask_secret "The tunnel's token (not shown as you type): ")"
    [ -n "$token" ] || { echo "No token, so no tunnel." >&2; return 0; }
    mkdir -p --mode=0755 /usr/share/keyrings
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" \
        > /etc/apt/sources.list.d/cloudflared.list
    apt-get update -qq && apt-get install -y -qq cloudflared >/dev/null
    # In a file only root reads, not in the command, which every user can see.
    mkdir -p --mode=0700 /etc/cloudflared
    (umask 077; printf '%s' "$token" > /etc/cloudflared/token)
    cat > /etc/systemd/system/cloudflared.service <<'END'
[Unit]
Description=Cloudflare Tunnel to Syntext
Wants=network-online.target
After=network-online.target

[Service]
DynamicUser=yes
LoadCredential=token:/etc/cloudflared/token
ExecStart=/usr/bin/cloudflared tunnel --no-autoupdate run --token-file ${CREDENTIALS_DIRECTORY}/token
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
END
    # A tunnel made for the Docker version points to http://app:3000. This name lets
    # it stay as it is, so going from one to the other changes nothing at Cloudflare.
    grep -qE '^127\.0\.0\.1[[:space:]]+app$' /etc/hosts || echo "127.0.0.1 app" >> /etc/hosts
    systemctl daemon-reload
    systemctl enable -q cloudflared
    systemctl restart cloudflared
    echo "The tunnel is on. At Cloudflare its public hostname is http://app:3000 or http://localhost:3000."
}

fetch_syntext() {
    # The newest release in the public registry; api/desktop_updates.py does the same.
    local at=https://ghcr.io token found digest
    token="$(curl -fsSL "$at/token?scope=repository:sarsue/syntextai:pull" | python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])')"
    found="$(curl -fsSL -H "Authorization: Bearer $token" -H "Accept: application/vnd.oci.image.manifest.v1+json" \
        "$at/v2/sarsue/syntextai/manifests/linux")" || { echo "There is no release to download yet. Put Syntext-linux.run in this folder." >&2; return 1; }
    digest="$(printf '%s' "$found" | python3 -c 'import json, sys; print(json.load(sys.stdin)["layers"][0]["digest"])')"
    curl -fL -H "Authorization: Bearer $token" "$at/v2/sarsue/syntextai/blobs/$digest" -o "$1"
    echo "${digest#sha256:}  $1" | sha256sum -c --quiet
}

if [ "$DOCKER" = 0 ]; then
    step "Syntext"
    WORK="$(mktemp -d)"
    trap 'rm -rf "$WORK"' EXIT
    if [ -f Syntext-linux.run ]; then cp Syntext-linux.run "$WORK/"; else fetch_syntext "$WORK/Syntext-linux.run"; fi
    chown -R "$USER_NAME" "$WORK"
    loginctl enable-linger "$USER_NAME"         # so it runs while nobody is signed in
    for _ in $(seq 1 20); do [ -S "/run/user/$(id -u "$USER_NAME")/bus" ] && break; sleep 0.5; done
    (cd "$HOME_DIR" && as_user sh "$WORK/Syntext-linux.run" --service && as_user "$HOME_DIR/.local/bin/syntext" autoupdate on)

    if ! command -v ollama >/dev/null 2>&1; then
        case "$(ask "Run AI models on this machine, with Ollama? [y/N] ")" in y|Y|yes|Yes) step "Ollama"; install_ollama ;; esac
    fi
    if [ ! -f /etc/cloudflared/token ]; then
        echo "A Cloudflare Tunnel lets people reach Syntext from anywhere. If another Syntext uses the"
        echo "same tunnel, stop that one first, or visitors land on either of the two."
        case "$(ask "Set up a tunnel now? [y/N] ")" in y|Y|yes|Yes) step "Cloudflare Tunnel"; install_tunnel ;; esac
    fi
else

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
fi

step "Done"
# Prefer the Wi-Fi address: a phone's tethering address goes away when the phone
# is unplugged.
ADDR=""
[ -n "$WIFI_IF" ] && ADDR="$(ip -4 -o addr show "$WIFI_IF" 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1)"
[ -n "$ADDR" ] || ADDR="$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -1)"
cat <<EOF

This machine is ready.

  Its address on your network:  ${ADDR:-unknown (check the network cable or Wi-Fi)}

From your Mac, connect with:

  ssh ${USER_NAME}@${ADDR:-<address>}

EOF
if [ "$DOCKER" = 1 ]; then
    echo "Syntext is in ~/syntext. Sign out and back in (or reconnect over SSH) once, so"
    echo "you can use Docker without sudo."
else
    echo "Syntext runs now. Its settings are in ~/.syntext/.env and its database's in"
    echo "~/.syntext/database.conf. After a change: systemctl --user restart syntext"
fi
echo "The laptop can now go back downstairs: lid closed, plugged in."
