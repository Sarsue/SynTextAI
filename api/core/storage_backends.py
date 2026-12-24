"""Where uploaded documents physically live.

SyntextAI stores every uploaded document privately and serves it through a
short-lived signed URL, never a public link. This module is the one place that
knows *where* the bytes are. Two backends:

  local  (default)  a folder on the server's disk, STORAGE_DIR. Nothing else to
                    run; back up that folder and you have backed up the files.
  s3                any S3-compatible object store: self-hosted MinIO or Garage,
                    Amazon S3, or another provider. Set STORAGE_BACKEND=s3.

The rest of the app calls the thin wrappers in core/utils.py and never touches a
backend directly, so adding a backend is adding a class here.

The serving URL is the one subtle part. The browser opens a cited PDF in an
iframe, and an iframe cannot send a login header, so each backend hands back a
URL that proves its own validity rather than relying on one:

  - s3 returns a presigned URL, signed by the object store itself.
  - local returns a URL to this app's own /files/raw route carrying an expiry
    and an HMAC signature; the route checks the signature instead of a login.

Either way the link honours the #page=N citation anchor, stops working after
SIGNED_URL_TTL, and the frontend never has to change between backends.

The wrappers in core/utils.py (store_document, download_document, and so on)
are backend-neutral and call through to the backend get_backend() returns.
"""
import os
import re
import hmac
import base64
import hashlib
import logging
import shutil
from abc import ABC, abstractmethod
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO, Iterable, Optional
from urllib.parse import quote

from .urls import public_app_url

logger = logging.getLogger(__name__)

# Long enough to read a document, short enough that a leaked link is a
# non-event. Refreshed every time the viewer opens a file.
SIGNED_URL_TTL = timedelta(minutes=30)

# File extension to MIME type. Used when storing (so the object carries the
# right Content-Type) and when the local /files/raw route serves bytes back, so
# the browser renders a PDF inline instead of downloading it.
_MIME_TYPES = {
    'pdf': 'application/pdf',
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'png': 'image/png',
    'gif': 'image/gif',
    'txt': 'text/plain',
    'md': 'text/markdown',
    'doc': 'application/msword',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xls': 'application/vnd.ms-excel',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'ppt': 'application/vnd.ms-powerpoint',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'csv': 'text/csv',
    'mp4': 'video/mp4',
    'mov': 'video/quicktime',
    'mp3': 'audio/mpeg',
    'm4a': 'audio/mp4',
    'wav': 'audio/wav',
    'webm': 'video/webm',
}


def content_type_for(name: str) -> str:
    """MIME type for a filename or object path, by its extension."""
    ext = name.lower().rsplit('.', 1)[-1] if '.' in name else ''
    return _MIME_TYPES.get(ext, 'application/octet-stream')


# ── Signed local URLs ────────────────────────────────────────────────────────
#
def saved_as(object_path: str) -> str:
    """The header that makes a browser save a stored file under its own name.

    Stored names carry the file's row id in front (workspace_object_path),
    which nobody wants in their Downloads folder.
    """
    name = object_path.rsplit("/", 1)[-1]
    number, dash, rest = name.partition("-")
    return f"attachment; filename*=UTF-8''{quote(rest if dash and number.isdigit() and rest else name, safe='')}"


# The local backend cannot ask a cloud to sign a URL, so the app signs its own:
# a link to /files/raw carrying the object path, an expiry, and an HMAC over
# both. Anyone can open the link until it expires; nobody can forge one for a
# path they were not given, because forging the signature needs the secret.
#
# The secret is INTERNAL_API_SECRET, which a self-hosted install already sets
# for worker-to-API calls. Without it the local backend cannot serve files, so
# signing returns None and the viewer shows "can't open this" rather than a
# link anyone could tamper with.

def _signing_secret() -> str:
    return (os.getenv("INTERNAL_API_SECRET") or os.getenv("FILE_SIGNING_SECRET") or "").strip()


def _sign(object_path: str, expiry: int) -> str:
    message = f"{object_path}\n{expiry}".encode("utf-8")
    digest = hmac.new(_signing_secret().encode("utf-8"), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def verify_signature(object_path: str, expiry: int, signature: str) -> bool:
    """True if this signature was minted here for this exact path and expiry,
    and the expiry has not passed. Constant-time, so a wrong signature does not
    leak how much of it was right."""
    import time
    secret = _signing_secret()
    if not secret or not signature:
        return False
    if expiry < int(time.time()):
        return False
    return hmac.compare_digest(_sign(object_path, expiry), signature)


class StorageBackend(ABC):
    """One place the bytes live. Object paths are backend-relative, always of
    the shape workspaces/{id}/{file_id}-{name} that workspace_object_path
    builds; a backend never invents its own layout."""

    @abstractmethod
    def save(self, object_path: str, data: bytes, content_type: str) -> None: ...

    def save_stream(self, object_path: str, stream: BinaryIO, content_type: str) -> None:
        """Save from a file object. Backends that can stream override this;
        a recording can be gigabytes, and this default holds it all at once."""
        self.save(object_path, stream.read(), content_type)

    def local_path(self, object_path: str) -> Optional[Path]:
        """The file on this server's disk, for backends that have one."""
        return None

    @abstractmethod
    def read(self, object_path: str) -> Optional[bytes]: ...

    @abstractmethod
    def delete(self, object_path: str) -> None: ...

    @abstractmethod
    def exists(self, object_path: str) -> bool: ...

    @abstractmethod
    def move(self, source_path: str, target_path: str) -> bool: ...

    @abstractmethod
    def list_prefix(self, prefix: str) -> Iterable[str]: ...

    @abstractmethod
    def signed_url(self, object_path: str, ttl: timedelta, download: bool = False) -> Optional[str]: ...


class LocalStorageBackend(StorageBackend):
    """Files on the server's own disk, under STORAGE_DIR.

    STORAGE_DIR is read on every call rather than cached, so a test pointing it
    at a temp directory takes effect without rebuilding the backend. The API and
    the worker must mount the same directory, since one writes what the other
    reads.
    """

    @property
    def _root(self) -> Path:
        return Path(os.getenv("STORAGE_DIR", "/app/data/files")).resolve()

    def _resolve(self, object_path: str) -> Path:
        # An object path ends in a user-supplied filename, so it could in
        # principle carry "..". Resolve and confirm the result stays under the
        # root: a path that escapes is refused, never written or read.
        root = self._root
        if os.name == "nt":
            # Names Windows cannot store, such as a web page called "What is RAG?".
            object_path = re.sub(r'[<>:"|?*\\\x00-\x1f]', "_", object_path)
        target = (root / object_path).resolve()
        if target != root and root not in target.parents:
            raise ValueError(f"Object path escapes storage root: {object_path!r}")
        return target

    def save(self, object_path: str, data: bytes, content_type: str) -> None:
        target = self._resolve(object_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def save_stream(self, object_path: str, stream: BinaryIO, content_type: str) -> None:
        target = self._resolve(object_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as out:
            shutil.copyfileobj(stream, out, 1024 * 1024)

    def local_path(self, object_path: str) -> Optional[Path]:
        target = self._resolve(object_path)
        return target if target.is_file() else None

    def read(self, object_path: str) -> Optional[bytes]:
        try:
            target = self._resolve(object_path)
        except ValueError:
            return None
        if not target.is_file():
            return None
        return target.read_bytes()

    def delete(self, object_path: str) -> None:
        try:
            target = self._resolve(object_path)
        except ValueError:
            return
        if target.is_file():
            target.unlink()

    def exists(self, object_path: str) -> bool:
        try:
            return self._resolve(object_path).is_file()
        except ValueError:
            return False

    def move(self, source_path: str, target_path: str) -> bool:
        source = self._resolve(source_path)
        if not source.is_file():
            return False
        target = self._resolve(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        return True

    def list_prefix(self, prefix: str) -> Iterable[str]:
        # A prefix, as S3 means it: "workspaces/7/" is a folder, and
        # "workspaces/7/12-" is everything in it that starts with "12-".
        folder, _, start = prefix.rpartition("/")
        base = self._resolve(folder)
        if not base.is_dir():
            return
        root = self._root
        for path in (base.rglob("*") if not start else base.glob("*")):
            if path.is_file() and path.name.startswith(start):
                yield path.relative_to(root).as_posix()

    def signed_url(self, object_path: str, ttl: timedelta, download: bool = False) -> Optional[str]:
        import time
        if not _signing_secret():
            logger.error(
                "INTERNAL_API_SECRET is not set, so local document links cannot "
                "be signed. Set it (openssl rand -hex 32) to open documents."
            )
            return None
        expiry = int(time.time() + ttl.total_seconds())
        signature = _sign(object_path, expiry)
        # Percent-encode each segment but keep the separators, so the path still
        # ends in the real filename and extension. The frontend viewer reads the
        # extension off the URL, and Chrome's PDF viewer needs #page=N to sit on
        # a .pdf URL.
        encoded = quote(object_path, safe="/")
        return f"{public_app_url()}/api/v1/files/raw/{encoded}?e={expiry}&s={signature}" + ("&download=true" if download else "")


class S3StorageBackend(StorageBackend):
    """Any S3-compatible object store.

    Points at AWS S3 by default; set S3_ENDPOINT_URL to a MinIO or Garage
    instance to self-host the storage too. Reads come back through presigned
    URLs the store signs itself, so the app never proxies the bytes.
    """

    def __init__(self):
        import boto3  # imported here so a local-only install needs no boto3

        self._bucket = os.environ["S3_BUCKET"]
        self._client = boto3.client(
            "s3",
            endpoint_url=os.getenv("S3_ENDPOINT_URL") or None,
            region_name=os.getenv("S3_REGION") or None,
            aws_access_key_id=os.getenv("S3_ACCESS_KEY_ID") or None,
            aws_secret_access_key=os.getenv("S3_SECRET_ACCESS_KEY") or None,
        )

    def save(self, object_path: str, data: bytes, content_type: str) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=object_path,
            Body=data,
            ContentType=content_type,
            # Without this the browser downloads instead of rendering, which
            # breaks the #page=N citation anchor.
            ContentDisposition="inline",
        )

    def save_stream(self, object_path: str, stream: BinaryIO, content_type: str) -> None:
        self._client.upload_fileobj(
            stream, self._bucket, object_path,
            ExtraArgs={"ContentType": content_type, "ContentDisposition": "inline"},
        )

    def read(self, object_path: str) -> Optional[bytes]:
        try:
            obj = self._client.get_object(Bucket=self._bucket, Key=object_path)
            return obj["Body"].read()
        except self._client.exceptions.NoSuchKey:
            return None
        except Exception as e:
            logger.error(f"Error reading {object_path} from S3: {e}")
            return None

    def delete(self, object_path: str) -> None:
        try:
            self._client.delete_object(Bucket=self._bucket, Key=object_path)
        except Exception as e:
            logger.error(f"Error deleting {object_path} from S3: {e}")

    def exists(self, object_path: str) -> bool:
        try:
            self._client.head_object(Bucket=self._bucket, Key=object_path)
            return True
        except Exception:
            return False

    def move(self, source_path: str, target_path: str) -> bool:
        if not self.exists(source_path):
            return False
        try:
            self._client.copy_object(
                Bucket=self._bucket,
                CopySource={"Bucket": self._bucket, "Key": source_path},
                Key=target_path,
            )
            self._client.delete_object(Bucket=self._bucket, Key=source_path)
            return True
        except Exception as e:
            logger.error(f"Error moving {source_path} to {target_path} in S3: {e}")
            return False

    def list_prefix(self, prefix: str) -> Iterable[str]:
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                yield item["Key"]

    def signed_url(self, object_path: str, ttl: timedelta, download: bool = False) -> Optional[str]:
        try:
            return self._client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": object_path,
                    "ResponseContentDisposition": saved_as(object_path) if download else "inline",
                },
                ExpiresIn=int(ttl.total_seconds()),
            )
        except Exception as e:
            logger.error(f"Error signing S3 URL for {object_path}: {e}")
            return None


_BACKENDS = {}


def get_backend() -> StorageBackend:
    """The configured backend. Built once per backend name and reused.

    Local is the default so a bare install stores files on disk with nothing
    else to run.
    """
    name = (os.getenv("STORAGE_BACKEND") or "local").strip().lower()
    if name not in _BACKENDS:
        if name == "s3":
            _BACKENDS[name] = S3StorageBackend()
        else:
            # Unknown names fall back to local rather than failing to boot, and
            # say so, so a typo degrades to "files on disk" instead of an outage.
            if name != "local":
                logger.warning("Unknown STORAGE_BACKEND %r; using local.", name)
            _BACKENDS[name] = LocalStorageBackend()
    return _BACKENDS[name]


def reset_backend_cache() -> None:
    """Drop the cached backend. For tests that switch STORAGE_BACKEND."""
    _BACKENDS.clear()
