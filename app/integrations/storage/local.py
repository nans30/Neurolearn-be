from pathlib import Path

from app.integrations.storage.base import StorageProvider


class LocalStorageProvider(StorageProvider):
    """Stores original uploaded files cleanly inside a configured local directory (e.g. Drive D)."""

    def __init__(self, base_dir: str) -> None:
        self.base_path = Path(base_dir).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _resolve_key(self, key: str) -> Path:
        clean_key = key.lstrip("/").replace("\\", "/")
        target = (self.base_path / clean_key).resolve()
        if self.base_path not in target.parents and target != self.base_path:
            raise ValueError("Invalid storage key path traversal attempt.")
        return target

    def put_object(self, key: str, data: bytes, *, content_type: str | None = None) -> str:
        _ = content_type
        target = self._resolve_key(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return key

    def get_object(self, key: str) -> bytes:
        target = self._resolve_key(key)
        if not target.is_file():
            raise FileNotFoundError(f"Stored object not found: {key}")
        return target.read_bytes()

    def delete_object(self, key: str) -> None:
        target = self._resolve_key(key)
        if target.is_file():
            target.unlink()

    def exists(self, key: str) -> bool:
        return self._resolve_key(key).is_file()
