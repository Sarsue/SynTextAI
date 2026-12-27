#!/bin/sh
# PostgreSQL, pgvector and Valkey from their official sources, into $1/postgres and $1/valkey, for any folder
# and any 64-bit Intel or AMD processor. linux/build.sh runs it inside manylinux, whose
# old system libraries make it start on any Linux since 2018. Needs a compiler and zlib.
#
# conda-forge's was tried first (2026-12-24): moved to another folder, it looks for its
# files where it was built.
set -eu
OUT=$1
POSTGRES=17.11      # the same as windows/build.ps1
PGVECTOR=v0.8.7
VALKEY=8.1.13      # Redis under its free licence; Redis' own stopped being free after 7.2
WORK=$(mktemp -d)
cd "$WORK"
curl -fsSL --retry 6 "https://ftp.postgresql.org/pub/source/v$POSTGRES/postgresql-$POSTGRES.tar.gz" | tar xz
curl -fsSL --retry 6 "https://github.com/pgvector/pgvector/archive/refs/tags/$PGVECTOR.tar.gz" | tar xz
cd "postgresql-$POSTGRES"
# The programs look for their libraries beside themselves.
./configure --quiet --prefix=/syntext --disable-rpath --without-readline --without-icu LDFLAGS="-Wl,-rpath,'\$\$ORIGIN/../lib',--disable-new-dtags" CFLAGS="-O2"
make -s -j"$(nproc)" world-bin >/dev/null
make -s install-world-bin DESTDIR="$WORK/made" >/dev/null
cd "$WORK"/pgvector-*
make -s OPTFLAGS="" PG_CONFIG="$WORK/made/syntext/bin/pg_config" >/dev/null    # not -march=native: any processor
make -s install PG_CONFIG="$WORK/made/syntext/bin/pg_config" >/dev/null
MADE="$WORK/made/syntext"
cp "$(ldd "$MADE/bin/postgres" "$MADE/bin/pg_dump" | awk '/libz\.so/ {print $3; exit}')" "$MADE/lib/"
rm -rf "$MADE/include" "$MADE/share/doc" "$MADE/share/man" "$MADE/lib/pgxs" "$MADE/lib/pkgconfig" "$MADE"/lib/*.a
for keep in initdb pg_ctl postgres psql pg_dump pg_restore; do strip "$MADE/bin/$keep"; done
for program in "$MADE"/bin/*; do
    case ${program##*/} in initdb|pg_ctl|postgres|psql|pg_dump|pg_restore) ;; *) rm "$program" ;; esac
done
mkdir -p "$OUT"
rm -rf "$OUT/postgres"
cp -a "$MADE" "$OUT/postgres"
cd "$WORK"
curl -fsSL --retry 6 "https://github.com/valkey-io/valkey/archive/refs/tags/$VALKEY.tar.gz" | tar xz
make -s -C "valkey-$VALKEY" -j"$(nproc)" BUILD_TLS=no USE_SYSTEMD=no >/dev/null
mkdir -p "$OUT/valkey"
cp "valkey-$VALKEY/src/valkey-server" "valkey-$VALKEY/COPYING" "$OUT/valkey/"
strip "$OUT/valkey/valkey-server"
cd /
rm -rf "$WORK"
