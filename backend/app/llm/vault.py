"""Private encryption key shared by provider settings and official OAuth grants."""

import os

from cryptography.fernet import Fernet

from app.config import Settings


def cipher(settings: Settings, *, create: bool = False) -> Fernet:
    if settings.app_master_key:
        return Fernet(settings.app_master_key)
    folder = settings.provider_key_dir
    path = folder / "provider.key"
    if create and not path.exists():
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                f.write(Fernet.generate_key())
                f.flush()
                os.fsync(f.fileno())
        except FileExistsError:
            pass
    return Fernet(path.read_bytes())
