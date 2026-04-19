# Private SaaS Cloud Controller

This project implements a small private cloud controller for a laboratory LAN. It supports:

- file upload through a web UI or HTTP API
- splitting uploaded files into fixed-size blocks
- encrypting each block before storage
- storing encrypted blocks on HDFS through WebHDFS
- automatic fallback to local storage when HDFS is not enabled
- rebuilding and downloading the original file after decryption and integrity checks
- deleting stored files and their encrypted blocks from the controller
- dashboard status for storage mode, block size, encryption, and integrity checks

## Features mapped to the assignment

1. `Divide file in segments/blocks`
   - `BLOCK_SIZE` controls how many bytes go into one block.
2. `Upload file on cloud in encrypted form`
   - each block is encrypted with `Fernet` before being written to HDFS/local cloud storage.
3. `Download file from cloud`
   - the controller reads encrypted blocks, decrypts them, verifies hashes, and rebuilds the original file.

## Project structure

- `app.py` : Flask-based cloud controller
- `uploads/` : local copy of original uploads
- `downloads/` : reconstructed downloads
- `utils/metadata/` : JSON metadata for each stored file
- `utils/cloud_store/` : local cloud fallback when HDFS is disabled

## Installation

```bash
pip install -r requirements.txt
```

## Run locally

```bash
python app.py
```

Open:

```text
http://127.0.0.1:5000
```

## HDFS configuration

The app uses WebHDFS. Set these environment variables before running:

```bash
set USE_HDFS=true
set HDFS_HOST=192.168.1.20
set HDFS_PORT=9870
set HDFS_USER=hadoop
set HDFS_BASE_PATH=/cloud-saas
set CLOUD_SECRET_KEY=your_fernet_key_here
```

To generate a valid Fernet key:

```python
from cryptography.fernet import Fernet
print(Fernet.generate_key().decode())
```

## API endpoints

- `GET /` : dashboard
- `GET /api/files` : list stored files and metadata
- `GET /api/status` : controller status for UI/dashboard
- `POST /api/upload` : upload file using form-data key `file`
- `GET /api/download/<file_id>` : rebuild and download original file
- `DELETE /api/files/<file_id>` : delete metadata and encrypted blocks

## Notes for LAN deployment

- Run the controller on a machine reachable from your laboratory LAN.
- Keep HDFS Namenode/DataNode services accessible to the controller machine.
- Replace the default encryption key with your own key before submission/demo.

## Deploy and host (Render quickest path)

This repository already includes `render.yaml`, so you can deploy with Render Blueprint.

1. Push this repository to GitHub.
2. In Render, go to **New + → Blueprint** and connect the repository.
3. Confirm service settings:
   - Build command: `pip install -r requirements.txt`
   - Start command: `gunicorn app:app`
   - Health check path: `/healthz`
4. Configure environment variables:
   - Required:
     - `CLOUD_SECRET_KEY` (strong Fernet key)
     - `USE_HDFS=false` (or `true` only when HDFS is reachable)
   - Optional:
     - `BLOCK_SIZE`
     - `MAX_CONTENT_LENGTH_MB`
     - `HDFS_HOST`
     - `HDFS_PORT`
     - `HDFS_USER`
     - `HDFS_BASE_PATH`

## True HDFS mode in production

If you want encrypted blocks stored in HDFS in production:

- Host this app where it has network access to HDFS NameNode/DataNodes (VM/container platform in your network or via private networking).
- Set `USE_HDFS=true` and all `HDFS_*` variables.
- Ensure firewall/network rules allow WebHDFS traffic.

## Operational hardening checklist

- Keep debug mode disabled in production (`FLASK_DEBUG=false`, default).
- Rotate and securely store `CLOUD_SECRET_KEY` as a secret.
- Use HTTPS (Render provides TLS on managed domains).
- Use `/healthz` for health checks and monitor logs/alerts.

## Storage persistence note

When `USE_HDFS=false`, files are written to local folders (`uploads/`, `downloads/`, `utils/...`).
On many PaaS platforms, local disk is ephemeral, so use HDFS mode or attach persistent storage.
