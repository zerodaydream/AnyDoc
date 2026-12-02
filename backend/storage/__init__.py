"""File storage: `get_storage()` returns the configured store (Google Drive or R2)."""

from backend.storage.base import RangeBody, Storage, StoredObject, get_storage, set_storage

__all__ = ["RangeBody", "Storage", "StoredObject", "get_storage", "set_storage"]
