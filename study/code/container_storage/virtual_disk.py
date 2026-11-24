"""Compact a detached VHDX using Microsoft's virtual-disk API.

The caller owns stopping Docker and releasing its WSL disk first.
No guest file is removed. The API refuses a writable attached disk.
Reference: https://learn.microsoft.com/windows/win32/api/virtdisk/nf-virtdisk-compactvirtualdisk
"""

import ctypes
from ctypes import wintypes
from pathlib import Path
import uuid


class Guid(ctypes.Structure):
    _fields_ = [("data1", wintypes.DWORD), ("data2", wintypes.WORD),
                ("data3", wintypes.WORD), ("data4", ctypes.c_ubyte * 8)]


class StorageType(ctypes.Structure):
    _fields_ = [("device_id", wintypes.DWORD), ("vendor_id", Guid)]


class OpenParameters(ctypes.Structure):
    _fields_ = [("version", ctypes.c_int), ("rw_depth", wintypes.ULONG)]


class CompactParameters(ctypes.Structure):
    _fields_ = [("version", ctypes.c_int), ("reserved", wintypes.ULONG)]


def compact(path):
    disk = Path(path).resolve(strict=True)
    library = ctypes.WinDLL("virtdisk.dll")
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    library.OpenVirtualDisk.argtypes = [ctypes.POINTER(StorageType), wintypes.LPCWSTR,
                                       wintypes.DWORD, wintypes.DWORD,
                                       ctypes.POINTER(OpenParameters), ctypes.POINTER(wintypes.HANDLE)]
    library.OpenVirtualDisk.restype = wintypes.DWORD
    library.CompactVirtualDisk.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                          ctypes.POINTER(CompactParameters), ctypes.c_void_p]
    library.CompactVirtualDisk.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    vendor = Guid.from_buffer_copy(uuid.UUID("ec984aec-a0f9-47e9-901f-71415a66345b").bytes_le)
    storage = StorageType(3, vendor)
    handle = wintypes.HANDLE()
    parameters = OpenParameters(1, 1)
    result = library.OpenVirtualDisk(ctypes.byref(storage), str(disk), 0x00200000, 0,
                                     ctypes.byref(parameters), ctypes.byref(handle))

    if result:
        raise ctypes.WinError(result)

    try:
        compact = CompactParameters(1, 0)
        result = library.CompactVirtualDisk(handle, 0, ctypes.byref(compact), None)

        if result:
            raise ctypes.WinError(result)

    finally:
        kernel.CloseHandle(handle)

