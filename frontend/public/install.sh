#!/bin/bash
# Syntext on a Linux server: Ubuntu 22.04 or later, Intel or AMD, 8 GB of memory. In the server's terminal, paste:
#
#   curl -fsSL https://syntextai.com/install.sh | sudo bash
#
# It opens at https://<the server's address>, with a real certificate and no domain
# needed. With a domain that points at the server, now or any time later:
#
#   curl -fsSL https://syntextai.com/install.sh | sudo bash -s -- syntext.yourcompany.com
#
# What it does, and nothing else:
#   1. Checks that this server can run Syntext, before changing anything.
#   2. Makes a user named syntext, and installs Syntext there. It starts with the
#      server, updates itself, and keeps a backup of each of the last 7 days.
#   3. Installs Caddy (caddyserver.com), which gets the certificate and renews it.
#   4. Prints a private link to finish setup in a browser.
#
# Safe to run again. Everything is inside main, so a download cut short runs nothing.
set -euo pipefail

say() { printf '%s\n' "$*"; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }
# env after sudo, not before: sudo can carry over the XDG_RUNTIME_DIR of whoever is
# signed in, and it wins (GitHub's Ubuntu 22.04, 2026-12-27).
as_syntext() { (cd /home/syntext && sudo -u syntext -H env -u DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR="/run/user/$(id -u syntext)" "$@"); }

is_ip() { [[ $1 =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; }
# The address the internet sees. Many clouds do not show it to the server itself.
public_ip() { curl -4 -fsS --max-time 15 https://1.1.1.1/cdn-cgi/trace | sed -n 's/^ip=//p'; }

check() {
    [ "$(id -u)" = 0 ] || fail "Run this with sudo: curl -fsSL https://syntextai.com/install.sh | sudo bash"
    [ "$(uname -s)" = Linux ] || fail "Syntext runs on a Linux server. On this computer, open it in your browser."
    [ "$(uname -m)" = x86_64 ] || fail "Syntext needs an Intel or AMD server. This one is $(uname -m). Choose x86 when you create it."
    { command -v apt-get && [ -d /run/systemd/system ]; } >/dev/null || fail "Syntext needs Ubuntu 22.04 or later."
    local memory; memory=$(awk '/^MemTotal/ {print int($2 / 1024)}' /proc/meminfo)
    [ "$memory" -ge 7000 ] || fail "Syntext needs 8 GB of memory. This server has $(((memory + 512) / 1024)) GB."
    local free; free=$(df -Pm /home | awk 'NR == 2 {print int($4 / 1024)}')
    [ -x /home/syntext/.syntext-app/program/python/bin/python ] || [ "$free" -ge 12 ] || fail "Syntext needs at least 12 GB of free disk space, and more for your documents. This server has $free GB."
    local others; others=$(ss -Hltnp '( sport = :80 or sport = :443 )' | grep -v '"caddy"' || true)
    [ -z "$others" ] || fail "Another program already uses port 80 or 443 on this server: $(sed -n 's/.*users:(("\([^"]*\)".*/\1/p' <<< "$others" | sort -u | paste -sd ' '). Syntext needs a server of its own."
    [ ! -s /etc/caddy/Caddyfile ] || ! command -v caddy >/dev/null || grep -q '^# Syntext' /etc/caddy/Caddyfile ||
        fail "Caddy already serves something else on this server. Syntext needs a server of its own."
}

# Fails with what to do when a domain does not lead here yet.
choose_address() {
    local ip; ip=${SYNTEXT_IP:-$(public_ip)} || true
    is_ip "$ip" || fail "Could not find this server's public address. Check its internet connection, then run this again."
    ADDRESS=${1:-}
    if [ -z "$ADDRESS" ]; then
        # Run again without a domain, it keeps the one it has.
        ADDRESS=$(sed -n 's|^APP_URL=https://||p' /home/syntext/.syntext/.env 2>/dev/null | tail -1) || true
        { [ -z "$ADDRESS" ] || is_ip "$ADDRESS"; } && ADDRESS=$ip
    fi
    is_ip "$ADDRESS" && return
    [[ $ADDRESS =~ ^([A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}$ ]] || fail "\"$ADDRESS\" is not a domain. Write it like syntext.yourcompany.com, without https://"
    getent ahostsv4 "$ADDRESS" | awk '{print $1}' | grep -qx "$ip" || fail "$ADDRESS does not point to this server yet.
Where you manage the domain, add an A record for $ADDRESS with the value $ip
(at Cloudflare, set it to DNS only). Wait a few minutes, then run this again."
}

fetch() {
    # The newest release that passed every check (.github/workflows/linux.yml), as
    # api/desktop_updates.py gets it: used only if its SHA-256 is the registry's.
    local at=https://ghcr.io token found digest
    token=$(curl -fsSL "$at/token?scope=repository:sarsue/syntextai:pull" | sed 's/.*"token":"\([^"]*\)".*/\1/')
    found=$(curl -fsSL -H "Authorization: Bearer $token" -H "Accept: application/vnd.oci.image.manifest.v1+json" "$at/v2/sarsue/syntextai/manifests/linux")
    digest=$(printf '%s' "$found" | tr -d ' \n' | sed 's/.*"layers":\[{[^]]*"digest":"sha256:\([0-9a-f]*\)".*/\1/')
    [ ${#digest} = 64 ] || fail "Could not find the Syntext download. Try again in a few minutes."
    curl -fL --progress-bar --retry 5 -H "Authorization: Bearer $token" "$at/v2/sarsue/syntextai/blobs/sha256:$digest" -o "$1"
    echo "$digest  $1" | sha256sum -c --quiet || fail "The download is damaged. Run this again."
}

install_syntext() {
    id syntext >/dev/null 2>&1 || useradd --create-home --shell /bin/bash syntext
    chmod 700 /home/syntext
    loginctl enable-linger syntext          # so it runs while nobody is signed in
    local i; for i in $(seq 40); do [ -S "/run/user/$(id -u syntext)/bus" ] && break; sleep 0.5; done

    # Its settings first, so that every link it makes has the right address.
    as_syntext mkdir -p .syntext
    local env=/home/syntext/.syntext/.env
    [ -f "$env" ] || as_syntext sh -c 'umask 077; printf "%s\n" "# Settings for this Syntext. After a change: sudo syntext restart" "DAILY_BACKUPS=7" > .syntext/.env'
    CHANGED=0
    if ! grep -qx "APP_URL=https://$ADDRESS" "$env"; then
        CHANGED=1
        sed -i '/^APP_URL=/d' "$env"
        echo "APP_URL=https://$ADDRESS" >> "$env"
    fi

    cat > /usr/local/bin/syntext <<'WRAP'
#!/bin/sh
# Syntext belongs to the user syntext. This runs its commands as that user.
[ "$(id -u)" = 0 ] || exec sudo "$0" "$@"
cd /home/syntext || exit 1
run() { sudo -u syntext -H env -u DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR="/run/user/$(id -u syntext)" "$@"; }
if [ "${1:-}" = restart ]; then run systemctl --user restart syntext; exit; fi
run /home/syntext/.local/bin/syntext "$@"
WRAP
    chmod 755 /usr/local/bin/syntext

    if [ -n "${SYNTEXT_INSTALLER:-}" ] || [ ! -x /home/syntext/.syntext-app/program/python/bin/python ]; then
        local work; work=$(mktemp -d)
        # shellcheck disable=SC2064
        trap "rm -rf '$work'" EXIT
        say "Downloading Syntext (about 1.5 GB)."
        if [ -n "${SYNTEXT_INSTALLER:-}" ]; then cp "$SYNTEXT_INSTALLER" "$work/Syntext-linux.run"; else fetch "$work/Syntext-linux.run"; fi
        chown -R syntext "$work"
        as_syntext sh "$work/Syntext-linux.run" --service
        rm -rf "$work"
    elif [ "$CHANGED" = 1 ]; then
        as_syntext systemctl --user restart syntext
    fi
    as_syntext .local/bin/syntext autoupdate on >/dev/null
}

wait_for_syntext() {
    say "Starting Syntext. The first time takes a minute or two."
    local i port
    for i in $(seq 200); do
        port=$(cut -d' ' -f1 /home/syntext/.syntext/running 2>/dev/null) || port=""
        if [ -n "$port" ] && curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1; then PORT=$port; return; fi
        sleep 3
    done
    tail -n 20 /home/syntext/.syntext/logs/app.log >&2 2>/dev/null || true
    fail "Syntext did not start. The lines above may say why."
}

install_caddy() {
    if ! command -v caddy >/dev/null; then
        say "Setting up the secure address."
        export DEBIAN_FRONTEND=noninteractive
        local quiet="-o DPkg::Lock::Timeout=300 -qq"        # a new server is often still updating itself
        # shellcheck disable=SC2086
        { apt-get $quiet update && apt-get $quiet install -y gnupg ca-certificates; } >/dev/null
        curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
        echo "deb [signed-by=/usr/share/keyrings/caddy-stable-archive-keyring.gpg] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main" > /etc/apt/sources.list.d/caddy-stable.list
        chmod 644 /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
        # shellcheck disable=SC2086
        { apt-get $quiet update && apt-get $quiet install -y caddy; } >/dev/null
    fi
    # A certificate for a plain address lasts 6 days, the only kind Let's Encrypt gives
    # one; Caddy renews it. A browser does not say which address it wants, so
    # default_sni answers for it.
    local sni="" tls="" profile=""
    if is_ip "$ADDRESS"; then sni="default_sni $ADDRESS"; profile="profile shortlived"; fi
    # Another certificate authority: the test in linux.yml, or a company's own.
    local authority="${SYNTEXT_ACME:+dir $SYNTEXT_ACME}"
    [ -z "$profile$authority" ] || tls="tls {
		issuer acme {
			$profile
			$authority
		}
	}"
    cat > /etc/caddy/Caddyfile <<END_CADDY
# Syntext. Written by install.sh, which writes it again each time it runs.
{
	$sni
}
$ADDRESS {
	$tls
	reverse_proxy 127.0.0.1:$PORT
}
END_CADDY
    caddy fmt --overwrite /etc/caddy/Caddyfile >/dev/null
    if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
        ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
    fi
    systemctl enable -q caddy
    systemctl reload-or-restart caddy
}

wait_for_certificate() {
    say "Getting the certificate for https://$ADDRESS"
    local i; for i in $(seq 60); do
        # Straight to this server: some clouds do not let one reach its own public address.
        curl -fsS --max-time 10 --connect-to "::127.0.0.1:443" "https://$ADDRESS/health" >/dev/null 2>&1 && return
        sleep 3
    done
    fail "Syntext is installed, but https://$ADDRESS has no certificate yet.
The usual reason: your provider's firewall is closed. Where you manage this server,
allow incoming traffic on ports 80 and 443 from anywhere. Then run this again."
}

main() {
    check
    choose_address "${1:-}"
    install_syntext
    wait_for_syntext
    install_caddy
    wait_for_certificate
    local link; link=$(as_syntext .local/bin/syntext link)
    say ""
    if [[ $link == *setup?code=* ]]; then
        say "Syntext is ready. Open this link in your browser to finish setup:"
        say ""
        say "  $link"
        say ""
        say "Keep it to yourself. Whoever opens it first owns this Syntext."
        say "To see it again: sudo syntext link"
    else
        say "Syntext is ready at $link"
    fi
}

main "$@"
