"""Read-only, intentionally minimal system capacity report."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys

SCHEMA_VERSION = 1
ARCH_ALIASES = {
    'x86_64': 'x86_64', 'amd64': 'x86_64', 'x64': 'x86_64',
    'i386': 'x86', 'i486': 'x86', 'i586': 'x86', 'i686': 'x86', 'x86': 'x86',
    'aarch64': 'arm64', 'arm64': 'arm64',
    'armv7l': 'arm32', 'armv6l': 'arm32', 'arm': 'arm32',
    'riscv64': 'riscv64', 'ppc64le': 'ppc64le', 'ppc64': 'ppc64',
    's390x': 's390x', 'loongarch64': 'loongarch64',
}


def architecture():
    """Normalize platform-reported architecture; it may reflect process emulation."""
    return ARCH_ALIASES.get(platform.machine().lower(), 'unknown')


def positive_integer(value):
    return value if type(value) is int and value > 0 else None


def parse_linux_meminfo(text):
    """Extract kernel-reported total and available bytes, without guessing."""
    result = {}
    invalid = set()
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        key = fields[0]
        if key not in ('MemTotal:', 'MemAvailable:'):
            continue
        if key in result or key in invalid:
            invalid.add(key)
            continue
        if len(fields) != 3 or fields[2] != 'kB' or not fields[1].isascii() or not fields[1].isdigit():
            invalid.add(key)
            continue
        # Bound malformed values before conversion, including maliciously large fields.
        if len(fields[1]) > 16:
            invalid.add(key)
            continue
        result[key] = int(fields[1]) * 1024
    for key in invalid:
        result.pop(key, None)
    total = positive_integer(result.get('MemTotal:'))
    available = result.get('MemAvailable:')
    if total is None or type(available) is not int or available < 0 or available > total:
        available = None
    return total, available


def linux_memory():
    try:
        return parse_linux_meminfo(Path('/proc/meminfo').read_text(encoding='ascii'))
    except (OSError, UnicodeError):
        return None, None


class MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ('dwLength', ctypes.c_uint32), ('dwMemoryLoad', ctypes.c_uint32),
        ('ullTotalPhys', ctypes.c_uint64), ('ullAvailPhys', ctypes.c_uint64),
        ('ullTotalPageFile', ctypes.c_uint64), ('ullAvailPageFile', ctypes.c_uint64),
        ('ullTotalVirtual', ctypes.c_uint64), ('ullAvailVirtual', ctypes.c_uint64),
        ('ullAvailExtendedVirtual', ctypes.c_uint64),
    ]


def windows_memory():
    try:
        query = ctypes.WinDLL('kernel32', use_last_error=True).GlobalMemoryStatusEx
        query.argtypes = [ctypes.POINTER(MemoryStatusEx)]
        query.restype = ctypes.c_int
        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(status)
        if not query(ctypes.byref(status)):
            return None, None
        total = positive_integer(status.ullTotalPhys)
        available = status.ullAvailPhys if total is not None and status.ullAvailPhys <= total else None
        return total, available
    except (AttributeError, OSError, ValueError):
        return None, None


def macos_memory():
    # macOS has no directly equivalent, conservative MemAvailable counter.
    # A fixed, absolute OS tool path avoids searching user-controlled PATH.
    try:
        output = subprocess.run(
            ['/usr/sbin/sysctl', '-n', 'hw.memsize'],
            capture_output=True, check=True, timeout=2, text=True,
        ).stdout.strip()
        total = positive_integer(int(output)) if output.isascii() and output.isdigit() and len(output) <= 18 else None
        return total, None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None


def system_family():
    if sys.platform.startswith('linux'):
        return 'linux'
    if sys.platform == 'win32':
        return 'windows'
    if sys.platform == 'darwin':
        return 'macos'
    return 'other'


def collect_memory(family):
    if family == 'linux':
        total, available = linux_memory()
        source = 'proc_meminfo'
    elif family == 'windows':
        total, available = windows_memory()
        source = 'global_memory_status_ex'
    elif family == 'macos':
        total, available = macos_memory()
        source = 'sysctl_hw_memsize'
    else:
        total = available = None
        source = 'unsupported'
    return {'total_bytes': total, 'available_bytes': available,
            'source': source, 'status': 'available' if total is not None and available is not None
            else 'partial' if total is not None else 'unavailable'}


def disk_report(path):
    # Avoid obvious remote/UNC or URI paths. OS-mounted remote filesystems
    # may be indistinguishable here: users must supply an explicitly local path.
    normalized_prefix = path[:2].replace('\\', '/')
    if normalized_prefix == '//' or '://' in path:
        return {'status': 'rejected_path', 'total_bytes': None, 'free_bytes': None}
    try:
        usage = shutil.disk_usage(path)
    except (OSError, ValueError, OverflowError):
        return {'status': 'unavailable', 'total_bytes': None, 'free_bytes': None}
    if usage.total <= 0 or usage.free < 0 or usage.free > usage.total:
        return {'status': 'unavailable', 'total_bytes': None, 'free_bytes': None}
    return {'status': 'available', 'total_bytes': usage.total, 'free_bytes': usage.free}


def build_report(disk_path=None):
    family = system_family()
    report = {
        'schema_version': SCHEMA_VERSION,
        'system_family': family,
        'cpu': {'architecture': architecture(),
                'logical_cores_reported': positive_integer(os.cpu_count()),
                'process_bitness': struct.calcsize('P') * 8},
        'memory': collect_memory(family),
    }
    if disk_path is not None:
        report['disk'] = disk_report(disk_path)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Print a minimal read-only JSON capability report. No machine identifiers.',
        allow_abbrev=False,
    )
    parser.add_argument('--disk', metavar='LOCAL_PATH',
                        help='Optional disk capacity for an explicitly local path; path is not printed.')
    args = parser.parse_args(argv)
    report = build_report(args.disk)
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True))
    return 2 if 'disk' in report and report['disk']['status'] != 'available' else 0


if __name__ == '__main__':
    sys.exit(main())
