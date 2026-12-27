#!/bin/bash
# Puts everything Syntext needs into one folder, out/Syntext, and makes the installer
# out/Syntext-linux.run from it. The Linux twin of windows/build.ps1; keep them alike:
#
#   python/     Python and our packages     postgres/   PostgreSQL with pgvector
#   models/     the document reader's       tesseract/  text in scans of some scripts
#   fonts/      for drafts saved as PDF     valkey/     Redis under its free licence
#   api/ speech/ frontend/build/ docs/  Syntext
#
# Runs on GitHub's Linux machine (.github/workflows/linux.yml), which has Docker, Node
# and uv. Docker is only a way to an old Linux to build on; nothing here ships with it.
set -euo pipefail
CODE=$(cd "$(dirname "$0")/.." && pwd)
OUT="$CODE/out/Syntext"
WORK="$CODE/out/work"
mkdir -p "$OUT" "$WORK"
step() { echo "== $1 ($SECONDS s)"; }

step "Python and the packages"
uv python install 3.12 --install-dir "$WORK/python"
cp -a "$(find "$WORK/python" -maxdepth 1 -type d -name 'cpython-3.12.*' | head -1)" "$OUT/python"
rm -f "$OUT"/python/lib/python3.12/EXTERNALLY-MANAGED
PYTHON="$OUT/python/bin/python3.12"
ln -sf python3.12 "$OUT/python/bin/python"
uv pip install --python "$PYTHON" --break-system-packages --index-strategy unsafe-best-match \
    --extra-index-url https://download.pytorch.org/whl/cpu -r "$CODE/api/requirements.txt" -r "$CODE/speech/requirements.txt"

step "PostgreSQL and Valkey"
docker run --rm -v "$CODE/linux:/linux:ro" -v "$OUT:/out" quay.io/pypa/manylinux_2_28_x86_64 \
    sh -c 'dnf install -y -q zlib-devel bison flex perl >/dev/null && sh /linux/database.sh /out && chown -R '"$(id -u):$(id -g)"' /out/postgres /out/valkey'

step "The document reader's models"
export HF_HOME="$OUT/models/hf" HF_HUB_DISABLE_SYMLINKS=1 DOCLING_ARTIFACTS_PATH="$OUT/models/docling"
DOCLING=("$PYTHON" "$OUT/python/bin/docling-tools" models download -o "$OUT/models/docling")
"${DOCLING[@]}" layout tableformer
"${DOCLING[@]}" rapidocr $(for l in ch cyrillic korean arabic devanagari el th; do echo "--rapidocr-backend-lang onnxruntime:$l"; done)
"$PYTHON" -c "from transformers import AutoTokenizer; AutoTokenizer.from_pretrained('Qwen/Qwen3-Embedding-0.6B')"
"$PYTHON" -c "from rapidocr import EngineType as E, RapidOCR; RapidOCR(params={'Det.engine_type': E.ONNXRUNTIME, 'Cls.engine_type': E.ONNXRUNTIME, 'Rec.engine_type': E.ONNXRUNTIME})"

step "Tesseract"
# conda-forge's runs from any folder, on any Linux since 2014, with its libraries beside it.
curl -fsSL --retry 6 -o "$WORK/mamba.tar.bz2" https://micro.mamba.pm/api/micromamba/linux-64/latest
"$PYTHON" -c "import sys, tarfile; tarfile.open(sys.argv[1]).extract('bin/micromamba', sys.argv[2], filter='data')" "$WORK/mamba.tar.bz2" "$WORK"
MAMBA_ROOT_PREFIX="$WORK/mamba" "$WORK/bin/micromamba" create -y -q -p "$WORK/tesseract" -c conda-forge tesseract=5
mkdir -p "$OUT/tesseract/bin" "$OUT/tesseract/lib" "$OUT/tesseract/tessdata"
cp "$WORK/tesseract/bin/tesseract" "$OUT/tesseract/bin/"
ldd "$WORK/tesseract/bin/tesseract" | awk -v from="$WORK/tesseract" 'index($3, from) {print $3}' | while read -r library; do
    cp -L "$library" "$OUT/tesseract/lib/"
done
ln -s bin/tesseract "$OUT/tesseract/tesseract"
cp -r "$WORK/tesseract/share/tessdata/configs" "$OUT/tesseract/tessdata/configs"
for language in eng osd vie ara fas urd; do
    curl -fsSL --retry 6 -o "$OUT/tesseract/tessdata/$language.traineddata" "https://github.com/tesseract-ocr/tessdata_fast/raw/main/$language.traineddata"
done

step "Fonts"
# The ones the Docker image has (Dockerfile).
mkdir -p "$OUT/fonts" "$WORK/fonts"
(cd "$WORK/fonts" && { sudo -n apt-get update -qq || true; } && apt-get download -q fonts-noto-core fonts-droid-fallback fonts-nanum && for d in *.deb; do dpkg -x "$d" .; done)
find "$WORK/fonts" \( -name 'NotoSans-*' -o -name 'NotoSansArabic-*' -o -name 'NotoSansDevanagari-*' -o -name 'NotoSansThai-*' \
    -o -name 'NotoSansHebrew-*' -o -name 'DroidSansFallback.ttf' -o -name 'DroidSansFallbackFull.ttf' -o -name 'NanumGothic*.ttf' \) -type f \
    | grep -E '(-|/)(Regular|Bold|Italic|BoldItalic)\.|Droid|NanumGothic(Bold)?\.ttf' | xargs -I{} cp {} "$OUT/fonts/"
ls "$OUT/fonts"

step "Syntext"
(cd "$CODE/frontend" && npm ci --no-audit --no-fund --progress=false && npm run build)
mkdir -p "$OUT/frontend" "$OUT/docs"
cp -r "$CODE/frontend/build" "$OUT/frontend/build"
cp -r "$CODE/api" "$CODE/speech" "$OUT/"
rm -rf "$OUT/api/tests" "$OUT/api/evals"
cp "$CODE/README.md" "$CODE/LICENSE" "$CODE/frontend/public/icon-512.png" "$OUT/"
git -C "$CODE" rev-parse HEAD | tr -d '\n' > "$OUT/version"
cp "$CODE/docs/DEVELOPERS.md" "$OUT/docs/"
cp -r "$CODE/docs/translations" "$OUT/docs/translations"
find "$OUT" -name __pycache__ -type d -prune -exec rm -rf {} +

step "The installer"
{
    sed "s/^SIZE=.*/SIZE=$(du -sm "$OUT" | cut -f1)/; s/^LINES_HERE=.*/LINES_HERE=$(wc -l < "$CODE/linux/install.sh")/" "$CODE/linux/install.sh"
    tar c -C "$OUT" --owner=0 --group=0 . | gzip -5
} > "$CODE/out/Syntext-linux.run"
chmod +x "$CODE/out/Syntext-linux.run"
step "Done: $(du -sm "$OUT" | cut -f1) MB, the installer $(du -m "$CODE/out/Syntext-linux.run" | cut -f1) MB"
