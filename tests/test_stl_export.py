"""Exercise both STL export paths using real binary files, without Fusion."""

from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_export_logic import Occurrence, utils


def binary_stl(count=1):
    triangle = struct.pack('<12fH', 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
    return b'\0' * 80 + struct.pack('<I', count) + triangle * count


class ExportManager:
    def __init__(self, payload, outcome=True):
        self.payload = payload
        self.outcome = outcome
        self.options = []

    def createSTLExportOptions(self, occurrence, filename):
        options = SimpleNamespace(filename=filename)
        self.options.append(options)
        return options

    def execute(self, options):
        if self.payload is not None:
            filename = options.filename
            if not filename.lower().endswith('.stl'):
                filename += '.stl'
            Path(filename).write_bytes(self.payload)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class StlExportTests(unittest.TestCase):
    def run_case(self, route, payload, outcome=True, stale=False, name='link'):
        with tempfile.TemporaryDirectory() as directory:
            meshes = Path(directory, 'meshes')
            meshes.mkdir()
            target = meshes / (name if name.lower().endswith('.stl') else name + '.stl')
            if stale:
                target.write_bytes(binary_stl(2))
            manager = ExportManager(payload, outcome)
            occurrence = Occurrence(name, name + ':1', bodies=[object()])
            kwargs = {'export_entries': [{'occurrence': occurrence, 'export_name': name}]} if route == 'entries' else {}
            with patch.object(utils.adsk.fusion, 'MeshRefinementSettings',
                              SimpleNamespace(MeshRefinementLow=0), create=True), \
                    patch.object(utils, 'is_visible', return_value=True), \
                    patch.object(utils.os, 'remove', return_value=None):
                result = utils.export_stl(SimpleNamespace(exportManager=manager), directory,
                                          [SimpleNamespace(allOccurrences=[occurrence])], **kwargs)
            expected = {'exported': [name], 'failed': []} if payload == binary_stl() and outcome is True else {'exported': [], 'failed': [name]}
            self.assertEqual(result, expected)
            if expected['exported']:
                self.assertTrue(target.is_file())
                self.assertEqual(target.read_bytes(), payload)
                self.assertEqual(target.stat().st_size, 134)
                self.assertEqual(struct.unpack('<I', target.read_bytes()[80:84])[0], 1)
            for options in manager.options:
                self.assertFalse(options.sendToPrintUtility)
                self.assertTrue(options.isBinaryFormat)
                self.assertEqual(options.meshRefinement, 0)

    def test_normal_binary_output(self):
        for route in ('entries', 'components'):
            for name in ('link', 'link.stl'):
                with self.subTest(route=route, name=name):
                    self.run_case(route, binary_stl(), name=name)

    def test_false_even_when_file_was_written(self):
        for route in ('entries', 'components'):
            with self.subTest(route=route):
                self.run_case(route, binary_stl(), outcome=False)

    def test_missing_output(self):
        for route in ('entries', 'components'):
            with self.subTest(route=route):
                self.run_case(route, None)

    def test_corrupt_output(self):
        for route in ('entries', 'components'):
            for payload in (b'', b'broken', binary_stl(0), binary_stl()[:-1],
                            binary_stl() + b'extra', binary_stl()[:80] + struct.pack('<I', 2) + binary_stl()[84:]):
                with self.subTest(route=route, payload=payload[:84]):
                    self.run_case(route, payload)

    def test_stale_file_cannot_substitute_for_missing_output(self):
        for route in ('entries', 'components'):
            with self.subTest(route=route):
                self.run_case(route, None, stale=True)

    def test_stale_file_is_replaced_by_valid_new_output(self):
        for route in ('entries', 'components'):
            with self.subTest(route=route):
                self.run_case(route, binary_stl(), stale=True)

    def test_execute_exception(self):
        for route in ('entries', 'components'):
            with self.subTest(route=route):
                self.run_case(route, None, outcome=RuntimeError('export failed'))


if __name__ == '__main__':
    unittest.main()
