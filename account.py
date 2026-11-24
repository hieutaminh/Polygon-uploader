"""Local account storage for Polygon Tutor on Windows."""
import base64
import json
import os
from pathlib import Path
import ctypes
from ctypes import wintypes
import tempfile


def data_dir():
    folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PolygonTutor"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def protect(text, decrypt=False):
    if os.name != "nt":
        raise ValueError("Credential storage requires Windows. Use session credentials on this OS.")
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]
    payload = base64.b64decode(text) if decrypt else text.encode("ascii")
    buffer = ctypes.create_string_buffer(payload)
    src = Blob(len(payload), ctypes.cast(buffer, ctypes.c_void_p))
    dest = Blob()
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = library.CryptUnprotectData if decrypt else library.CryptProtectData
    if not operation(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        value = ctypes.string_at(dest.data, dest.size)
        return value.decode("ascii") if decrypt else base64.b64encode(value).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.data))


def save(key, secret):
    if not key.strip() or not secret.strip():
        raise ValueError("Enter both Polygon credentials.")
    payload = base64.b64encode(json.dumps([key.strip(), secret.strip()]).encode()).decode()
    encrypted = protect(payload)
    with tempfile.NamedTemporaryFile(dir=data_dir(), delete=False, mode="w", encoding="ascii") as f:
        f.write(encrypted)
    os.replace(f.name, data_dir() / "account.dpapi")


def credentials():
    key, secret = os.getenv("POLYGON_API_KEY"), os.getenv("POLYGON_API_SECRET")
    if key or secret:
        if not (key and secret):
            raise ValueError("Set both POLYGON_API_KEY and POLYGON_API_SECRET.")
        return key, secret
    saved = data_dir() / "account.dpapi"
    if saved.exists():
        return json.loads(base64.b64decode(protect(saved.read_text(), decrypt=True)))
    return None

