# ADR-0011: Files are stored in Google Drive (OAuth `drive.file`), not on local disk

Status: accepted · Date: 2026-11-30

## Context
Owner request (2026-11-30): remove local file storage under `var/`, keep uploads, originals and viewer renditions in
Google Drive, and wipe what was stored locally. EveryDoc will later be a hosted service; the owner asked which approach
lets real users use it. Rules that apply: 5 (originals immutable, never in Postgres, not fully in memory without
reason), 8 (owner scoping), secrets out of git.

## Decision
1. **Backend**: `backend/storage/gdrive.py`, Drive API v3 over the existing `httpx` dependency (no Google client
   library). `LocalDiskStorage` and `DATA_DIR` are gone. Tests use an in-memory fake (`backend/tests/fake_storage.py`).
2. **Auth**: OAuth 2.0 refresh token, scope `https://www.googleapis.com/auth/drive.file` (non-sensitive: the app sees
   only files it created). `scripts/gdrive_auth.py` runs the consent once (Web application client, PKCE, redirect `http://127.0.0.1:8765`, `GDRIVE_AUTH_PORT`) and prints the token.
   `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` live in `.env`. The full `drive` scope is not
   used: it is restricted and needs a security assessment.
3. **Layout**: one app folder (found by app property `anydoc_root=1`, named by `GDRIVE_FOLDER_NAME`). Each file is
   named by its SHA-256 and found by app property `anydoc_key=<sha256>`, so `storage_key` in Postgres is unchanged
   and identical uploads share one file (purge's reference check still decides deletion).
4. **Upload**: the request body is spooled to a private temp file while hashed and size-checked, then sent with a
   resumable upload in 8 MiB chunks (multiples of 256 KiB); on `308` the next chunk starts at Drive's `Range`. Known
   size up front, dedupe before any upload, nothing sent for oversize or empty files.
5. **Reads**: parsers get a temp copy (`async with local_path(key)`) deleted on exit. The viewer's file and rendition
   endpoints stream from Drive (`alt=media`), passing a single-range `Range` header through for pdf.js.
6. **Errors**: rate limits, 5xx, network errors and missing config raise `StorageUnavailable` (HTTP 503, and a
   `TransientError` so the ingest worker retries). A revoked token says to rerun the consent script.

## Path to many users
Each user connects their own Drive: the same `drive.file` consent per user, refresh tokens stored encrypted per
`owner_id`, `get_storage()` returning a store for the request's principal. Files count against each user's quota.
If EveryDoc instead keeps every user's files in its own account, Drive is the wrong store (one account's quota, one
project's rate limits): use object storage (S3/GCS/R2) behind the same `Storage` protocol.

## Consequences
- Every upload, parse, table query and viewer read makes Drive calls; latency and availability follow Google's.
- A consent screen left in "Testing" status gets refresh tokens that expire after 7 days (Google docs); publish it.
- Temp files are short-lived and private (`mkstemp`); nothing persists under `var/`.
- Not verified against the live API yet (needs the owner's OAuth client): `206`/`Content-Range` on ranged
  downloads (the docs show `Range` but not the response), and `files.list` visibility of app-created files under
  `drive.file` (implied by the docs, not stated).
