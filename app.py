import base64
import hashlib
import io
import json
import os
import posixpath
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

import requests
from cryptography.fernet import Fernet
from flask import Flask, jsonify, render_template, request, send_file


BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
DOWNLOAD_DIR = BASE_DIR / "downloads"
METADATA_DIR = BASE_DIR / "utils" / "metadata"
LOCAL_CLOUD_DIR = BASE_DIR / "utils" / "cloud_store"

for directory in (UPLOAD_DIR, DOWNLOAD_DIR, METADATA_DIR, LOCAL_CLOUD_DIR):
    directory.mkdir(parents=True, exist_ok=True)


def _build_fernet() -> Fernet:
    secret = os.getenv("CLOUD_SECRET_KEY")
    if not secret:
        raw_key = hashlib.sha256(b"lab-cloud-saas-default-key").digest()
        secret = base64.urlsafe_b64encode(raw_key).decode("ascii")
    return Fernet(secret.encode("ascii"))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_filename(name: str) -> str:
    sanitized = Path(name).name.strip().replace(" ", "_")
    return sanitized or f"file_{secrets.token_hex(4)}"


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class WebHDFSClient:
    def __init__(self) -> None:
        self.host = os.getenv("HDFS_HOST", "127.0.0.1")
        self.port = int(os.getenv("HDFS_PORT", "9870"))
        self.user = os.getenv("HDFS_USER", "hadoop")
        self.base_path = os.getenv("HDFS_BASE_PATH", "/cloud-saas")
        self.enabled = os.getenv("USE_HDFS", "false").lower() == "true"

    def _url(self, path: str, operation: str, **params: str) -> str:
        merged = {"op": operation, "user.name": self.user, **params}
        query = "&".join(f"{key}={quote(str(value))}" for key, value in merged.items())
        full_path = posixpath.join(self.base_path, path.lstrip("/"))
        return f"http://{self.host}:{self.port}/webhdfs/v1{full_path}?{query}"

    def mkdirs(self, path: str) -> None:
        if not self.enabled:
            return
        response = requests.put(self._url(path, "MKDIRS"), timeout=10)
        response.raise_for_status()

    def write_bytes(self, path: str, data: bytes) -> None:
        if not self.enabled:
            raise RuntimeError("HDFS is disabled")
        parent = posixpath.dirname(path)
        if parent:
            self.mkdirs(parent)
        init_response = requests.put(
            self._url(path, "CREATE", overwrite="true"),
            allow_redirects=False,
            timeout=10,
        )
        init_response.raise_for_status()
        redirect_url = init_response.headers["Location"]
        upload_response = requests.put(redirect_url, data=data, timeout=30)
        upload_response.raise_for_status()

    def read_bytes(self, path: str) -> bytes:
        if not self.enabled:
            raise RuntimeError("HDFS is disabled")
        init_response = requests.get(
            self._url(path, "OPEN"),
            allow_redirects=False,
            timeout=10,
        )
        init_response.raise_for_status()
        redirect_url = init_response.headers["Location"]
        download_response = requests.get(redirect_url, timeout=30)
        download_response.raise_for_status()
        return download_response.content

    def delete_path(self, path: str, recursive: bool = False) -> None:
        if not self.enabled:
            raise RuntimeError("HDFS is disabled")
        response = requests.delete(
            self._url(path, "DELETE", recursive=str(recursive).lower()),
            timeout=10,
        )
        response.raise_for_status()


class StorageBackend:
    def __init__(self) -> None:
        self.hdfs = WebHDFSClient()

    def store_block(self, block_path: str, payload: bytes) -> dict:
        if self.hdfs.enabled:
            self.hdfs.write_bytes(block_path, payload)
            return {"type": "hdfs", "path": block_path}

        local_path = LOCAL_CLOUD_DIR / block_path.replace("/", os.sep).lstrip(os.sep)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(payload)
        return {"type": "local", "path": str(local_path)}

    def load_block(self, location: dict) -> bytes:
        if location["type"] == "hdfs":
            return self.hdfs.read_bytes(location["path"])
        return Path(location["path"]).read_bytes()

    def delete_block(self, location: dict) -> None:
        if location["type"] == "hdfs":
            self.hdfs.delete_path(location["path"])
            return
        local_path = Path(location["path"])
        if local_path.exists():
            local_path.unlink()


app = Flask(__name__, template_folder="templates", static_folder="static")
app.jinja_env.filters["filesizeformat"] = (
    lambda x: f"{x / 1024:.1f} KB" if x < 1024 * 1024 else f"{x / 1024 / 1024:.1f} MB"
)

fernet = _build_fernet()
storage = StorageBackend()
BLOCK_SIZE = int(os.getenv("BLOCK_SIZE", str(1024 * 1024)))
MAX_CONTENT_LENGTH = int(os.getenv("MAX_CONTENT_LENGTH_MB", "250")) * 1024 * 1024
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH


def _format_timestamp(value: str) -> str:
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return value
    return timestamp.astimezone().strftime("%d %b %Y, %I:%M %p")


def _status_label() -> str:
    return "HDFS Active" if storage.hdfs.enabled else "Local Fallback"


def _ensure_unique_upload_path(filename: str) -> Path:
    candidate = UPLOAD_DIR / filename
    if not candidate.exists():
        return candidate

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    counter = 1
    while True:
        candidate = UPLOAD_DIR / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _serialize_metadata(metadata: dict) -> dict:
    return {
        **metadata,
        "uploaded_at_display": _format_timestamp(metadata["uploaded_at"]),
    }



def _metadata_path(file_id: str) -> Path:
    return METADATA_DIR / f"{file_id}.json"


def _list_metadata() -> list[dict]:
    items = []
    for metadata_file in sorted(METADATA_DIR.glob("*.json")):
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        items.append(_serialize_metadata(metadata))
    return sorted(items, key=lambda item: item["uploaded_at"], reverse=True)


def _save_metadata(file_id: str, metadata: dict) -> None:
    _metadata_path(file_id).write_text(json.dumps(metadata, indent=2), encoding="utf-8")


def _load_metadata(file_id: str) -> dict:
    path = _metadata_path(file_id)
    if not path.exists():
        raise FileNotFoundError(file_id)
    return json.loads(path.read_text(encoding="utf-8"))


def _encrypt_and_store(file_id: str, filename: str, source: BinaryIO) -> dict:
    blocks = []
    file_sha = hashlib.sha256()
    total_size = 0
    block_index = 0

    while True:
        chunk = source.read(BLOCK_SIZE)
        if not chunk:
            break
        total_size += len(chunk)
        file_sha.update(chunk)
        encrypted = fernet.encrypt(chunk)
        cloud_block_path = f"{file_id}/{filename}.part{block_index:04d}.bin"
        location = storage.store_block(cloud_block_path, encrypted)
        blocks.append(
            {
                "index": block_index,
                "size": len(chunk),
                "plain_sha256": _hash_bytes(chunk),
                "encrypted_sha256": _hash_bytes(encrypted),
                "location": location,
            }
        )
        block_index += 1

    if not blocks:
        encrypted = fernet.encrypt(b"")
        cloud_block_path = f"{file_id}/{filename}.part0000.bin"
        location = storage.store_block(cloud_block_path, encrypted)
        blocks.append(
            {
                "index": 0,
                "size": 0,
                "plain_sha256": _hash_bytes(b""),
                "encrypted_sha256": _hash_bytes(encrypted),
                "location": location,
            }
        )

    return {
        "file_id": file_id,
        "filename": filename,
        "size": total_size,
        "block_size": BLOCK_SIZE,
        "total_blocks": len(blocks),
        "file_sha256": file_sha.hexdigest(),
        "uploaded_at": _now_iso(),
        "encryption": "Fernet (symmetric)",
        "integrity": "SHA-256 block + file verification",
        "storage_mode": "hdfs" if storage.hdfs.enabled else "local-fallback",
        "blocks": blocks,
    }


def _rebuild_file(metadata: dict) -> bytes:
    output_path = DOWNLOAD_DIR / metadata["filename"]
    full_sha = hashlib.sha256()
    rebuilt_bytes = bytearray()

    with output_path.open("wb") as handle:
        for block in metadata["blocks"]:
            encrypted = storage.load_block(block["location"])
            decrypted = fernet.decrypt(encrypted)
            if _hash_bytes(decrypted) != block["plain_sha256"]:
                raise ValueError(f"Integrity check failed for block {block['index']}")
            handle.write(decrypted)
            rebuilt_bytes.extend(decrypted)
            full_sha.update(decrypted)

    if full_sha.hexdigest() != metadata["file_sha256"]:
        raise ValueError("Full file integrity check failed after rebuild")
    return bytes(rebuilt_bytes)


# HTML template migrated to templates/index.html with modern Tailwind/Dropzone UI



@app.route("/", methods=["GET"])
def index():
    files = _list_metadata()
    total_files = len(files)
    total_size = sum(f.get("size", 0) for f in files)
    total_blocks = sum(f.get("total_blocks", 0) for f in files)
    avg_blocks = total_blocks / total_files if total_files else 0

    return render_template(
        "index.html",
        files=files,
        total_files=total_files,
        total_size=total_size,
        total_blocks=total_blocks,
        avg_blocks=round(avg_blocks, 1),
        block_size=BLOCK_SIZE,
        encryption_label="Fernet",
        integrity_label="SHA-256",
        storage_mode=_status_label(),
    )



@app.route("/api/files", methods=["GET"])
def list_files():
    return jsonify(_list_metadata())

@app.route("/api/status", methods=["GET"])
def status():
    import shutil

    disk_usage = shutil.disk_usage(".")
    return jsonify({
        "storage_mode": _status_label(),
        "block_size": BLOCK_SIZE,
        "encryption": "Fernet",
        "integrity": "SHA-256",
        "total_files": len(_list_metadata()),
        "disk_free_gb": round(disk_usage.free / (1024**3), 1)
    })

@app.route("/healthz", methods=["GET"])
def healthz():
    return jsonify({"status": "ok", "storage_mode": _status_label()}), 200

@app.route("/api/files/<file_id>", methods=["DELETE"])
def delete_file(file_id):
    try:
        metadata_path = _metadata_path(file_id)
        if not metadata_path.exists():
            return jsonify({"success": False, "error": "File not found"}), 404

        metadata = _load_metadata(file_id)

        for block in metadata.get("blocks", []):
            storage.delete_block(block["location"])

        upload_copy = UPLOAD_DIR / metadata["filename"]
        if upload_copy.exists():
            upload_copy.unlink()

        download_copy = DOWNLOAD_DIR / metadata["filename"]
        if download_copy.exists():
            download_copy.unlink()

        metadata_path.unlink()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500



@app.route("/api/upload", methods=["POST"])
def upload_file():
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        return jsonify({"error": "Choose a file to upload."}), 400

    file_id = secrets.token_hex(8)
    filename = _safe_filename(uploaded.filename)
    upload_copy_path = _ensure_unique_upload_path(filename)
    stored_filename = upload_copy_path.name
    uploaded.stream.seek(0)
    upload_copy_path.write_bytes(uploaded.read())

    with upload_copy_path.open("rb") as handle:
        metadata = _encrypt_and_store(file_id, stored_filename, handle)

    _save_metadata(file_id, metadata)
    return jsonify(
        {
            "message": "File uploaded, segmented, encrypted, and stored successfully.",
            "file_id": file_id,
            "metadata": _serialize_metadata(metadata),
        }
    )


@app.route("/api/download/<file_id>", methods=["GET"])
def download_file(file_id: str):
    try:
        metadata = _load_metadata(file_id)
        rebuilt_file = _rebuild_file(metadata)
    except FileNotFoundError:
        return jsonify({"error": "File metadata not found."}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 500

    return send_file(
        io.BytesIO(rebuilt_file),
        as_attachment=True,
        download_name=metadata["filename"],
    )


@app.errorhandler(413)
def payload_too_large(_error):
    max_mb = round(MAX_CONTENT_LENGTH / (1024 * 1024))
    return jsonify({"error": f"File exceeds the {max_mb} MB upload limit."}), 413


if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=debug_mode)
