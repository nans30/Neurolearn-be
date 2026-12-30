from abc import ABC, abstractmethod


class StorageProvider(ABC):
    @abstractmethod
    def put_object(self, key: str, data: bytes, *, content_type: str | None = None) -> str:
        raise NotImplementedError

    @abstractmethod
    def get_object(self, key: str) -> bytes:
        raise NotImplementedError

    @abstractmethod
    def delete_object(self, key: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def exists(self, key: str) -> bool:
        raise NotImplementedError
