# Puts everything Syntext needs into one folder, out\Syntext:
#
#   python\     Python and our packages     postgres\   PostgreSQL with pgvector
#   models\     the document reader's       tesseract\  text in scans of some scripts
#   api\ speech\ frontend\build\ docs\      Syntext itself
#
# windows\syntext.iss makes the installer from it. Runs on GitHub's Windows
# machine (.github/workflows/windows.yml), which has Visual Studio, Node and uv.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"      # or Invoke-WebRequest takes minutes

$PostgresVersion = "16.15-1"
$PgvectorVersion = "v0.8.7"
$PythonVersion = "3.12"

$Code = Split-Path $PSScriptRoot
$Out = Join-Path $Code "out\Syntext"
$Work = Join-Path $Code "out\work"
New-Item -ItemType Directory -Force $Out, $Work | Out-Null

function Must { if ($LASTEXITCODE -ne 0) { throw "The step above failed ($LASTEXITCODE)." } }
function Step($name) { Write-Host "`n== $name ($([int]$Clock.Elapsed.TotalSeconds) s)" }
$Clock = [Diagnostics.Stopwatch]::StartNew()
$VsWhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$Vs = & $VsWhere -latest -products * -property installationPath

Step "Python and the packages"
# The builds uv uses get every security fix; python.org stops making Windows ones.
uv python install $PythonVersion --install-dir "$Work\python"; Must
$Found = Get-ChildItem "$Work\python" -Directory | Where-Object { $_.Name -like "cpython-$PythonVersion.*" } | Select-Object -First 1
Copy-Item $Found.FullName "$Out\python" -Recurse
Remove-Item "$Out\python\Lib\EXTERNALLY-MANAGED" -ErrorAction SilentlyContinue
$Python = "$Out\python\python.exe"
uv pip install --python $Python --break-system-packages --index-strategy unsafe-best-match `
    --extra-index-url https://download.pytorch.org/whl/cpu -r "$Code\api\requirements.txt" -r "$Code\speech\requirements.txt"; Must

Step "PostgreSQL"
Invoke-WebRequest "https://get.enterprisedb.com/postgresql/postgresql-$PostgresVersion-windows-x64-binaries.zip" -OutFile "$Work\pg.zip"
tar -xf "$Work\pg.zip" -C $Work; Must
$env:PGROOT = "$Work\pgsql"
git clone -q --depth 1 --branch $PgvectorVersion https://github.com/pgvector/pgvector.git "$Work\pgvector"; Must
cmd /c "call `"$Vs\VC\Auxiliary\Build\vcvars64.bat`" >nul && cd /d `"$Work\pgvector`" && nmake /nologo /F Makefile.win && nmake /nologo /F Makefile.win install"; Must
New-Item -ItemType Directory -Force "$Out\postgres" | Out-Null
foreach ($part in "bin", "lib", "share") { Copy-Item "$Work\pgsql\$part" "$Out\postgres\$part" -Recurse }
# The parts only for building against it, or for its own desktop tools.
Get-ChildItem "$Out\postgres" -Recurse -Include *.lib, *.pdb, wx*.dll, stackbuilder.exe | Remove-Item -Force
Remove-Item "$Out\postgres\share\doc", "$Out\postgres\share\locale" -Recurse -Force -ErrorAction SilentlyContinue

Step "The document reader's models"
$env:PYTHONUTF8 = "1"
$env:HF_HOME = "$Out\models\hf"
$env:HF_HUB_DISABLE_SYMLINKS = "1"            # symlinks need admin rights on Windows
$env:DOCLING_ARTIFACTS_PATH = "$Out\models\docling"
& "$Out\python\Scripts\docling-tools.exe" models download -o "$Out\models\docling" layout tableformer; Must
& "$Out\python\Scripts\docling-tools.exe" models download -o "$Out\models\docling" rapidocr `
    --rapidocr-backend-lang onnxruntime:ch --rapidocr-backend-lang onnxruntime:cyrillic `
    --rapidocr-backend-lang onnxruntime:korean --rapidocr-backend-lang onnxruntime:arabic `
    --rapidocr-backend-lang onnxruntime:devanagari --rapidocr-backend-lang onnxruntime:el `
    --rapidocr-backend-lang onnxruntime:th; Must
& $Python -c "from transformers import AutoTokenizer; AutoTokenizer.from_pretrained('Qwen/Qwen3-Embedding-0.6B')"; Must
& $Python -c "from rapidocr import EngineType as E, RapidOCR; RapidOCR(params={'Det.engine_type': E.ONNXRUNTIME, 'Cls.engine_type': E.ONNXRUNTIME, 'Rec.engine_type': E.ONNXRUNTIME})"; Must

Step "Tesseract"
choco install tesseract -y --no-progress | Out-Null; Must
New-Item -ItemType Directory -Force "$Out\tesseract\tessdata" | Out-Null
Copy-Item "$env:ProgramFiles\Tesseract-OCR\tesseract.exe", "$env:ProgramFiles\Tesseract-OCR\*.dll" "$Out\tesseract"
Copy-Item "$env:ProgramFiles\Tesseract-OCR\tessdata\configs" "$Out\tesseract\tessdata\configs" -Recurse
foreach ($language in "eng", "osd", "vie", "ara", "fas", "urd") {
    Invoke-WebRequest "https://github.com/tesseract-ocr/tessdata_fast/raw/main/$language.traineddata" -OutFile "$Out\tesseract\tessdata\$language.traineddata"
}

Step "Syntext"
Push-Location "$Code\frontend"
npm ci --no-audit --no-fund --progress=false; Must
npm run build; Must
Pop-Location
New-Item -ItemType Directory -Force "$Out\frontend", "$Out\docs" | Out-Null
Copy-Item "$Code\frontend\build" "$Out\frontend\build" -Recurse
Copy-Item "$Code\api" "$Out\api" -Recurse
Copy-Item "$Code\speech" "$Out\speech" -Recurse
Remove-Item "$Out\api\tests", "$Out\api\evals" -Recurse -Force
Copy-Item "$Code\README.md", "$Code\LICENSE" $Out
(git -C $Code rev-parse HEAD) | Set-Content "$Out\version" -NoNewline; Must
Copy-Item "$Code\docs\DEVELOPERS.md" "$Out\docs"
Copy-Item "$Code\docs\translations" "$Out\docs\translations" -Recurse
& $Python -c "import sys; from PIL import Image; Image.open(sys.argv[1]).convert('RGBA').save(sys.argv[2], sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])" "$Code\frontend\public\icon-512.png" "$Out\syntext.ico"; Must

Step "Microsoft's runtime"
# Beside the programs that need it, so a computer without it still runs them.
$Redist = Get-ChildItem "$Vs\VC\Redist\MSVC" -Directory | Where-Object { $_.Name -match "^\d" } | Sort-Object { [version]$_.Name } | Select-Object -Last 1
$Runtime = Get-ChildItem "$($Redist.FullName)\x64" -Recurse -Include msvcp140*.dll, vcruntime140*.dll, concrt140.dll, vcomp140.dll
foreach ($place in "python", "postgres\bin") { $Runtime | Copy-Item -Destination "$Out\$place" -Force }

Get-ChildItem $Out -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
$Files = Get-ChildItem $Out -Recurse -File
$Longest = ($Files | ForEach-Object { $_.FullName.Length - $Out.Length } | Measure-Object -Maximum).Maximum
$Size = [int](($Files | Measure-Object Length -Sum).Sum / 1MB)
# Windows refuses paths over 260; a person's own folder takes up to about 80.
if ($Longest -gt 180) { throw "A path inside Syntext is $Longest long, too long for some computers." }
Step "Done: $($Files.Count) files, $Size MB, longest path $Longest"
