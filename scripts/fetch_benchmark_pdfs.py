"""Download the benchmark PDFs (HVAC and small-business sets) from the old
Firebase storage bucket, for extraction experiments on the home server.

    GOOGLE_APPLICATION_CREDENTIALS=api/config/credentials.json \
        <python with google-cloud-storage> scripts/fetch_benchmark_pdfs.py <out dir> <urls file>

The urls file is one stored file_url per line (from the files table of the
local dev database, workspaces 7354 and 4219). Read-only: it downloads, never
writes to the bucket.
"""
import sys
from pathlib import Path

from google.cloud import storage

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
client = storage.Client()
for line in Path(sys.argv[2]).read_text().splitlines():
    url = line.strip()
    if not url:
        continue
    bucket, obj = url.split("storage.googleapis.com/", 1)[1].split("/", 1)
    name = obj.rsplit("/", 1)[1].split("-", 1)[1]
    client.bucket(bucket).blob(obj).download_to_filename(str(out / name))
    print("downloaded", name)
