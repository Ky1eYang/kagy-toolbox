"""Cross-platform OS credential store compatible with Antigravity (go-keyring) + DPAPI vault protection."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
from abc import ABC, abstractmethod

_GO_KEYRING_B64_PREFIX = "go-keyring-base64:"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class CredentialBackend(ABC):
    """Abstract interface for reading/writing/deleting raw credential bytes."""

    @abstractmethod
    def read(self, service: str, username: str) -> bytes | None:
        """Read raw credential payload bytes, or None if not found."""

    @abstractmethod
    def write(self, service: str, username: str, data: bytes) -> None:
        """Write raw credential payload bytes."""

    @abstractmethod
    def delete(self, service: str, username: str) -> bool:
        """Delete credential; return True if deleted, False if absent."""


if sys.platform == "win32":

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wt.DWORD),
            ("Type", wt.DWORD),
            ("TargetName", wt.LPWSTR),
            ("Comment", wt.LPWSTR),
            ("LastWritten", wt.FILETIME),
            ("CredentialBlobSize", wt.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wt.DWORD),
            ("AttributeCount", wt.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wt.LPWSTR),
            ("UserName", wt.LPWSTR),
        ]

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wt.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    def _advapi32() -> ctypes.WinDLL:
        dll = ctypes.WinDLL("advapi32", use_last_error=True)
        dll.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
        dll.CredReadW.restype = wt.BOOL
        dll.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wt.DWORD]
        dll.CredWriteW.restype = wt.BOOL
        dll.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
        dll.CredDeleteW.restype = wt.BOOL
        dll.CredFree.argtypes = [ctypes.c_void_p]
        dll.CredFree.restype = None
        return dll

    def _crypt32_and_kernel32() -> tuple[ctypes.WinDLL, ctypes.WinDLL]:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            wt.LPCWSTR,
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wt.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wt.BOOL
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB),
            ctypes.POINTER(wt.LPWSTR),
            ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wt.DWORD,
            ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wt.BOOL

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        return crypt32, kernel32


class WindowsCredentialBackend(CredentialBackend):
    """Windows Credential Manager backend storing raw UTF-8 bytes compatible with go-keyring."""

    @staticmethod
    def _target(service: str, username: str) -> str:
        return f"{service}:{username}"

    def read(self, service: str, username: str) -> bytes | None:
        if sys.platform != "win32":
            raise RuntimeError("WindowsCredentialBackend is only supported on Windows.")
        adv = _advapi32()
        pcred = ctypes.POINTER(_CREDENTIALW)()
        ok = adv.CredReadW(self._target(service, username), _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred))
        if not ok:
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return None
            raise ctypes.WinError(err)
        try:
            cred = pcred.contents
            return bytes(cred.CredentialBlob[: cred.CredentialBlobSize])
        finally:
            adv.CredFree(pcred)

    def write(self, service: str, username: str, data: bytes) -> None:
        if sys.platform != "win32":
            raise RuntimeError("WindowsCredentialBackend is only supported on Windows.")
        adv = _advapi32()
        buf = (ctypes.c_ubyte * len(data))(*data)
        cred = _CREDENTIALW(
            Flags=0,
            Type=_CRED_TYPE_GENERIC,
            TargetName=self._target(service, username),
            Comment=None,
            CredentialBlobSize=len(data),
            CredentialBlob=buf,
            Persist=_CRED_PERSIST_LOCAL_MACHINE,
            AttributeCount=0,
            Attributes=None,
            TargetAlias=None,
            UserName=username,
        )
        if not adv.CredWriteW(ctypes.byref(cred), 0):
            raise ctypes.WinError(ctypes.get_last_error())

    def delete(self, service: str, username: str) -> bool:
        if sys.platform != "win32":
            raise RuntimeError("WindowsCredentialBackend is only supported on Windows.")
        adv = _advapi32()
        ok = adv.CredDeleteW(self._target(service, username), _CRED_TYPE_GENERIC, 0)
        if not ok:
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return False
            raise ctypes.WinError(err)
        return True


class MacOSKeychainBackend(CredentialBackend):
    """macOS Keychain backend using the `security` CLI."""

    def read(self, service: str, username: str) -> bytes | None:
        proc = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", username, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            return None
        raw = proc.stdout.rstrip("\r\n")
        if raw.startswith(_GO_KEYRING_B64_PREFIX):
            return base64.b64decode(raw[len(_GO_KEYRING_B64_PREFIX) :])
        return raw.encode("utf-8")

    def write(self, service: str, username: str, data: bytes) -> None:
        encoded = _GO_KEYRING_B64_PREFIX + base64.b64encode(data).decode("ascii")
        proc = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", service, "-a", username, "-w", encoded],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "macOS Keychain write failed")

    def delete(self, service: str, username: str) -> bool:
        proc = subprocess.run(
            ["security", "delete-generic-password", "-s", service, "-a", username],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0


class LinuxSecretServiceBackend(CredentialBackend):
    """Linux Secret Service backend using `secret-tool`."""

    def read(self, service: str, username: str) -> bytes | None:
        for attr in ("username", "account"):
            proc = subprocess.run(
                ["secret-tool", "lookup", "service", service, attr, username],
                capture_output=True,
                timeout=10,
            )
            if proc.returncode == 0 and proc.stdout:
                raw = proc.stdout.rstrip(b"\r\n")
                if raw.startswith(_GO_KEYRING_B64_PREFIX.encode("ascii")):
                    return base64.b64decode(raw[len(_GO_KEYRING_B64_PREFIX) :])
                return raw
        return None

    def write(self, service: str, username: str, data: bytes) -> None:
        proc = subprocess.run(
            [
                "secret-tool",
                "store",
                "--label",
                f"{service}:{username}",
                "service",
                service,
                "username",
                username,
            ],
            input=data,
            capture_output=True,
            timeout=10,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", errors="replace").strip() or "secret-tool store failed")

    def delete(self, service: str, username: str) -> bool:
        deleted = False
        for attr in ("username", "account"):
            proc = subprocess.run(
                ["secret-tool", "clear", "service", service, attr, username],
                capture_output=True,
                timeout=10,
            )
            if proc.returncode == 0:
                deleted = True
        return deleted


def get_default_backend() -> CredentialBackend:
    """Return the OS-appropriate credential backend."""
    if sys.platform == "win32":
        return WindowsCredentialBackend()
    if sys.platform == "darwin":
        return MacOSKeychainBackend()
    return LinuxSecretServiceBackend()


def protect_vault_bytes(data: bytes) -> tuple[bytes, str]:
    """Encrypt/protect vault bytes (Windows DPAPI; 0600 file permissions on Unix)."""
    if sys.platform != "win32":
        return data, "plain_0600"

    crypt32, kernel32 = _crypt32_and_kernel32()
    src_buf = (ctypes.c_ubyte * len(data))(*data)
    in_blob = _DATA_BLOB(cbData=len(data), pbData=src_buf)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "kagy-toolbox account vault",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return bytes(out_blob.pbData[: out_blob.cbData]), "dpapi"
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def unprotect_vault_bytes(blob: bytes, storage_format: str) -> bytes:
    """Decrypt/unwrap vault bytes previously protected by `protect_vault_bytes`."""
    if storage_format == "plain_0600":
        return blob
    if storage_format != "dpapi":
        raise ValueError(f"Unsupported vault storage format: {storage_format}")
    if sys.platform != "win32":
        raise RuntimeError("DPAPI-protected account vaults can only be decrypted on Windows.")

    crypt32, kernel32 = _crypt32_and_kernel32()
    src_buf = (ctypes.c_ubyte * len(blob))(*blob)
    in_blob = _DATA_BLOB(cbData=len(blob), pbData=src_buf)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return bytes(out_blob.pbData[: out_blob.cbData])
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
