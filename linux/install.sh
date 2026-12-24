#!/bin/sh
# Syntext for Linux. Run this file:  sh Syntext-linux.run
#
#   --service   for a server: Syntext runs in the background and starts with the computer
#   --open      open Syntext when done
#
# For the person who runs it only, so nothing asks for a password. The program goes to
# ~/.syntext-app and is replaced by an update. Documents and data are in ~/.syntext and
# are never touched. To remove the program: syntext uninstall
set -eu
SIZE=0          # MB, and the lines before the program: linux/build.sh fills in both
LINES_HERE=0
OPEN=0 SERVICE=0
for word in "$@"; do
    case $word in
        --open) OPEN=1 ;;
        --service) SERVICE=1 ;;
        *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
    esac
done
fail() { echo "$1" >&2; exit 1; }
[ "$(uname -m)" = x86_64 ] || fail "This Syntext is for 64-bit Intel and AMD computers. This one is $(uname -m)."
[ "$(id -u)" != 0 ] || fail "Run this as yourself, not as root or with sudo. Syntext does not need it."
ldd --version 2>&1 | head -1 | awk '{split($NF, v, "."); exit !(v[1] > 2 || v[2] >= 28)}' || fail "This Linux is too old. Syntext needs one from 2018 or later."
HERE="$HOME/.syntext-app"
mkdir -p "$HERE"
FREE=$(df -Pm "$HERE" | awk 'NR == 2 {print $4}')
[ "$FREE" -gt $((SIZE + 2000)) ] || fail "Syntext needs $(((SIZE + 2000) / 1000 + 1)) GB of free space in $HOME. There is $((FREE / 1000)) GB."

echo "Installing Syntext. This takes a minute or two."
rm -rf "$HERE/program.new"
mkdir "$HERE/program.new"
tail -n +$((LINES_HERE + 1)) "$0" | tar xz -C "$HERE/program.new" || fail "This file is damaged or incomplete. Download it again."

RUNS=0
if [ -x "$HERE/program/python/bin/python" ]; then
    # A service would start it again while its files are being replaced.
    if systemctl --user is-enabled -q syntext 2>/dev/null; then RUNS=1; systemctl --user stop syntext; fi
    (cd "$HERE/program" && ./python/bin/python -m api.desktop stop --make-way) || fail "Syntext is still running. Close it, then try again."
fi
rm -rf "$HERE/program.old"
[ ! -d "$HERE/program" ] || mv "$HERE/program" "$HERE/program.old"
mv "$HERE/program.new" "$HERE/program"
rm -rf "$HERE/program.old"
# Kept, so an update that does not start can go back (api/desktop.py, go_back).
mkdir -p "$HERE/installer/now"
cp "$0" "$HERE/installer/now/Syntext-linux.run.new"
mv "$HERE/installer/now/Syntext-linux.run.new" "$HERE/installer/now/Syntext-linux.run"
chmod +x "$HERE/installer/now/Syntext-linux.run"

mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
cat > "$HOME/.local/bin/syntext" <<END
#!/bin/sh
cd "$HERE/program" && exec ./python/bin/python -m api.desktop "\$@"
END
chmod +x "$HOME/.local/bin/syntext"
cat > "$HOME/.local/share/applications/syntext.desktop" <<END
[Desktop Entry]
Type=Application
Name=Syntext
Comment=Answers from your company's documents
Exec="$HOME/.local/bin/syntext"
Icon=$HERE/program/icon-512.png
Terminal=true
Categories=Office;
END

echo "Syntext is installed. Open it from your applications, or with: $HOME/.local/bin/syntext"
if [ "$SERVICE" = 1 ]; then
    "$HOME/.local/bin/syntext" service on
elif [ "$RUNS" = 1 ]; then
    systemctl --user start syntext
elif [ "$OPEN" = 1 ]; then
    exec "$HOME/.local/bin/syntext"
fi
exit 0
