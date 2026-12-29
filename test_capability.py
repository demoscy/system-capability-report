import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import capability as cap


class MemInfoTests(unittest.TestCase):
    def test_standard(self):
        self.assertEqual(cap.parse_linux_meminfo('MemTotal: 16384 kB\nMemAvailable: 8192 kB\nSecret: 99 kB'), (16777216, 8388608))

    def test_no_guess(self):
        self.assertEqual(cap.parse_linux_meminfo('MemTotal: 128 kB\nMemFree: 10 kB'), (131072, None))

    def test_zero_available(self):
        self.assertEqual(cap.parse_linux_meminfo('MemTotal: 128 kB\nMemAvailable: 0 kB'), (131072, 0))

    def test_invalid_or_out_of_range(self):
        for content in ('MemTotal: 128 MB\nMemAvailable: 2 kB',
                        'MemTotal: -1 kB\nMemAvailable: 2 kB',
                        'MemTotal: 128 kB\nMemAvailable: 999 kB',
                        'MemTotal: 128 kB\nMemAvailable: -1 kB',
                        'MemTotal: 128 kB\nMemAvailable: 999999999999999999999 kB'):
            self.assertIsNone(cap.parse_linux_meminfo(content)[1])

    def test_duplicate_is_invalid(self):
        self.assertEqual(cap.parse_linux_meminfo('MemTotal: 128 kB\nMemAvailable: 2 kB\nMemAvailable: 3 kB'), (131072, None))

    def test_unknown_platform(self):
        self.assertEqual(cap.collect_memory('other')['status'], 'unavailable')

    def test_unreadable_linux(self):
        with patch.object(cap.Path, 'read_text', side_effect=OSError):
            self.assertEqual(cap.linux_memory(), (None, None))

    def test_macos_mock(self):
        with patch.object(cap.subprocess, 'run', return_value=Mock(stdout='1000\n')) as run:
            self.assertEqual(cap.macos_memory(), (1000, None))
            self.assertEqual(run.call_args.args[0], ['/usr/sbin/sysctl', '-n', 'hw.memsize'])

    def test_macos_failure(self):
        with patch.object(cap.subprocess, 'run', side_effect=OSError):
            self.assertEqual(cap.macos_memory(), (None, None))

    def test_windows_mock(self):
        def query(ptr):
            status = ptr._obj
            status.ullTotalPhys = 4096
            status.ullAvailPhys = 0
            return 1
        fn = Mock(side_effect=query)
        with patch.object(cap.ctypes, 'WinDLL', create=True, return_value=Mock(GlobalMemoryStatusEx=fn)):
            self.assertEqual(cap.windows_memory(), (4096, 0))

    def test_windows_bad_value(self):
        def query(ptr):
            ptr._obj.ullTotalPhys = 10
            ptr._obj.ullAvailPhys = 100
            return 1
        fn = Mock(side_effect=query)
        with patch.object(cap.ctypes, 'WinDLL', create=True, return_value=Mock(GlobalMemoryStatusEx=fn)):
            self.assertEqual(cap.windows_memory(), (10, None))

    def test_windows_api_failure(self):
        with patch.object(cap.ctypes, 'WinDLL', create=True, return_value=Mock(GlobalMemoryStatusEx=Mock(return_value=0))):
            self.assertEqual(cap.windows_memory(), (None, None))


class ReportTests(unittest.TestCase):
    def test_architectures(self):
        for original, normalized in [('AMD64','x86_64'), ('aarch64','arm64'), ('unexpected-sensitive-value','unknown')]:
            with patch.object(cap.platform, 'machine', return_value=original):
                self.assertEqual(cap.architecture(), normalized)

    def test_no_disk_call_by_default(self):
        with patch.object(cap.shutil, 'disk_usage') as usage:
            report = cap.build_report()
            self.assertNotIn('disk', report)
            usage.assert_not_called()
            self.assertEqual(set(report), {'schema_version','system_family','cpu','memory'})

    def test_reject_remote_looking_paths_without_stat(self):
        # All four two-character separator combinations can designate UNC paths.
        prefixes = tuple(a + b for a in ('/', '\\') for b in ('/', '\\'))
        with patch.object(cap.shutil, 'disk_usage') as usage:
            for family in ('linux', 'win32'):
                with patch.object(cap.sys, 'platform', family):
                    for prefix in prefixes:
                        for suffix in ('server/share', '?/UNC/server/share', './Device'):
                            with self.subTest(family=family, prefix=prefix, suffix=suffix):
                                self.assertEqual(cap.disk_report(prefix + suffix)['status'], 'rejected_path')
                    self.assertEqual(cap.disk_report('https://invalid.example')['status'], 'rejected_path')
            usage.assert_not_called()

    def test_windows_local_path_reaches_disk_api_without_disclosure(self):
        local = 'C:' + '\\' + 'private folder'
        with patch.object(cap.sys, 'platform', 'win32'), \
             patch.object(cap.shutil, 'disk_usage', return_value=Mock(total=1000, free=250)) as usage:
            report = cap.disk_report(local)
        usage.assert_called_once_with(local)
        self.assertEqual(report, {'status': 'available', 'total_bytes': 1000, 'free_bytes': 250})
        self.assertNotIn(local, json.dumps(report))

    def test_mixed_unc_cli_exit_no_path_disclosure(self):
        script = Path(__file__).with_name('capability.py')
        path = '/' + '\\' + 'private-server/private-share'
        process = subprocess.run([sys.executable, str(script), '--disk', path],
                                 capture_output=True, text=True)
        self.assertEqual(process.returncode, 2)
        self.assertEqual(json.loads(process.stdout)['disk']['status'], 'rejected_path')
        self.assertNotIn('private-server', process.stdout + process.stderr)

    def test_disk_failure_no_path_leak(self):
        with patch.object(cap.shutil, 'disk_usage', side_effect=OSError('private path')):
            report = cap.build_report('/private name')
            self.assertNotIn('private', json.dumps(report))
            self.assertEqual(report['disk']['status'], 'unavailable')

    def test_cli(self):
        script = Path(__file__).with_name('capability.py')
        process = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, check=True)
        data = json.loads(process.stdout)
        self.assertEqual(data['schema_version'], 1)
        self.assertNotIn('disk', data)
        self.assertEqual(process.stderr, '')

    def test_cli_explicit_local_disk(self):
        script = Path(__file__).with_name('capability.py')
        with tempfile.TemporaryDirectory(prefix='private-dir-') as path:
            process = subprocess.run([sys.executable, str(script), '--disk', path],
                                     capture_output=True, text=True, check=True)
            self.assertNotIn(path, process.stdout)
            self.assertEqual(json.loads(process.stdout)['disk']['status'], 'available')
            self.assertEqual(process.stderr, '')

    def test_cli_missing_disk(self):
        script = Path(__file__).with_name('capability.py')
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'private-not-existing')
            process = subprocess.run([sys.executable, str(script), '--disk', path],
                                     capture_output=True, text=True)
            self.assertEqual(process.returncode, 2)
            self.assertEqual(json.loads(process.stdout)['disk']['status'], 'unavailable')
            self.assertNotIn(path, process.stdout + process.stderr)


if __name__ == '__main__':
    unittest.main()
