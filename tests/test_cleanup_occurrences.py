import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
adsk = types.ModuleType('adsk')
adsk.core = types.ModuleType('adsk.core')
adsk.fusion = types.ModuleType('adsk.fusion')
for name, module in [('adsk', adsk), ('adsk.core', adsk.core),
                     ('adsk.fusion', adsk.fusion)]:
    sys.modules.setdefault(name, module)
spec = importlib.util.spec_from_file_location('cleanup_utils', ROOT / 'utils/utils.py')
utils = importlib.util.module_from_spec(spec)
spec.loader.exec_module(utils)


class Occurrence:
    def __init__(self, name, calls, result=True):
        self.component = types.SimpleNamespace(name=name)
        self.name = name + ':1'
        self.calls = calls
        self.result = result

    def deleteMe(self):
        self.calls.append(self.component.name)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Occurrences:
    def __init__(self, created, unrelated=None):
        self.created = iter(created)
        self.unrelated = unrelated
        self.count = 1

    def addNewComponent(self, transform):
        self.count += 1
        self.last = next(self.created)
        return self.last

    def item(self, index):
        return self.unrelated if self.unrelated is not None else self.last


class Body:
    def __init__(self, error=None):
        self.error = error
        self.targets = []

    def copyToComponent(self, target):
        self.targets.append(target)
        if self.error:
            raise self.error


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def occ(self, name, result=True):
        return Occurrence(name, self.calls, result)

    def copy(self, created, bodies, unrelated=None, stale=()):
        source = self.occ('source')
        sources = [dict(occurrence=source, export_name='link' + str(i), bodies=b)
                   for i, b in enumerate(bodies)]
        root = types.SimpleNamespace(allOccurrences=list(stale),
                                     occurrences=Occurrences(created, unrelated))
        matrix = types.SimpleNamespace(create=lambda: object())
        with patch.object(utils.adsk.core, 'Matrix3D', matrix, create=True), \
                patch.object(utils, 'export_link_sources', return_value=sources), \
                patch.object(utils, 'occurrence_part_key', return_value='source'):
            return utils.copy_occs(root)

    def assert_details(self, error, *details):
        rendered = str(error)
        for detail in details:
            self.assertIn(detail, rendered)

    def test_delete_success_in_reverse_order(self):
        utils.delete_occs([self.occ('first'), {'occurrence': self.occ('second')}])
        self.assertEqual(self.calls, ['second', 'first'])

    def test_delete_false_reports_name(self):
        with self.assertRaises(RuntimeError) as caught:
            utils.delete_occs([self.occ('remaining', False)])
        self.assert_details(caught.exception, 'remaining', 'deleteMe returned False')

    def test_delete_exception_and_false_try_every_entry(self):
        entries = [self.occ('first'), self.occ('false', False),
                   self.occ('throw', ValueError('locked by Fusion'))]
        with self.assertRaises(RuntimeError) as caught:
            utils.delete_occs(entries)
        self.assertEqual(self.calls, ['throw', 'false', 'first'])
        self.assert_details(caught.exception, 'throw', 'ValueError', 'locked by Fusion',
                            'false', 'deleteMe returned False')

    def test_cleanup_only_prefixed_components(self):
        keep = self.occ('unrelated')
        temp = self.occ(utils.TEMP_COMPONENT_PREFIX + 'old')
        utils.cleanup_temp_occs(types.SimpleNamespace(allOccurrences=[temp, keep]))
        self.assertEqual(self.calls, [temp.component.name])
        self.assertEqual(keep.component.name, 'unrelated')

    def test_stale_cleanup_failure_stops_copy(self):
        stale = self.occ(utils.TEMP_COMPONENT_PREFIX + 'old', False)
        with self.assertRaises(RuntimeError) as caught:
            self.copy([], [], stale=[stale])
        self.assert_details(caught.exception, stale.component.name, 'deleteMe returned False')

    def test_copy_success_uses_add_return_not_last_item(self):
        created, keep, body = self.occ('new'), self.occ('unrelated'), Body()
        entries = self.copy([created], [[body]], unrelated=keep)
        self.assertIs(entries[0]['occurrence'], created)
        self.assertEqual(body.targets, [created])
        self.assertEqual(keep.component.name, 'unrelated')
        self.assertEqual(self.calls, [])

    def test_empty_copy_is_deleted(self):
        self.assertEqual(self.copy([self.occ('new')], [[]]), [])
        self.assertEqual(self.calls, [utils.TEMP_COMPONENT_PREFIX + 'link0'])

    def test_empty_copy_cleanup_failure_is_reported_once(self):
        with self.assertRaises(RuntimeError) as caught:
            self.copy([self.occ('new', False)], [[]])
        self.assertEqual(self.calls, [utils.TEMP_COMPONENT_PREFIX + 'link0'])
        self.assert_details(caught.exception, 'link0', 'deleteMe returned False')

    def test_copy_error_kept_when_cleanup_succeeds(self):
        original = ValueError('copy failed')
        with self.assertRaises(ValueError) as caught:
            self.copy([self.occ('a'), self.occ('b')], [[Body()], [Body(original)]])
        self.assertIs(caught.exception, original)
        self.assertEqual(self.calls, [utils.TEMP_COMPONENT_PREFIX + 'link1',
                                      utils.TEMP_COMPONENT_PREFIX + 'link0'])

    def test_copy_and_multiple_cleanup_errors_are_all_visible(self):
        with self.assertRaises(RuntimeError) as caught:
            self.copy([self.occ('a', False), self.occ('b', RuntimeError('locked'))],
                      [[Body()], [Body(ValueError('copy failed'))]])
        self.assertEqual(self.calls, [utils.TEMP_COMPONENT_PREFIX + 'link1',
                                      utils.TEMP_COMPONENT_PREFIX + 'link0'])
        self.assert_details(caught.exception, 'copy failed', 'link1', 'locked',
                            'link0', 'deleteMe returned False')

    def run_export_finally(self, original=None, delete_result=True):
        try:
            if original is not None:
                raise original
        finally:
            utils.delete_occs([self.occ('export-temp', delete_result)])

    def test_export_success_cleanup_failure_does_not_succeed(self):
        with self.assertRaises(RuntimeError) as caught:
            self.run_export_finally(delete_result=False)
        self.assert_details(caught.exception, 'export-temp', 'deleteMe returned False')

    def test_export_error_and_cleanup_error_are_both_visible(self):
        original = ValueError('STL export failed')
        with self.assertRaises(RuntimeError) as caught:
            self.run_export_finally(original, RuntimeError('export cleanup locked'))
        self.assertIs(caught.exception.__context__, original)
        self.assert_details(caught.exception, 'STL export failed', 'export-temp',
                            'export cleanup locked')

    def test_export_error_is_unchanged_when_cleanup_succeeds(self):
        original = ValueError('STL export failed')
        with self.assertRaises(ValueError) as caught:
            self.run_export_finally(original)
        self.assertIs(caught.exception, original)

    def test_run_displays_both_errors_in_ui_and_runtime_status(self):
        core = types.SimpleNamespace(**{name: Mock(__file__=str(ROOT / 'core' / (name + '.py'))) for name in
                                       ('Link', 'Joint', 'Write', 'JointDiagnostics')})
        modules = {'cleanup_entry.utils': types.SimpleNamespace(utils=utils),
                   'cleanup_entry.core': core,
                   'cleanup_entry.tools': types.SimpleNamespace(
                       validate_export_package=Mock(__file__=str(ROOT / 'tools/validate_export_package.py')))}
        entry_spec = importlib.util.spec_from_file_location(
            'cleanup_entry.URDF_Exporter', ROOT / 'URDF_Exporter.py')
        entry = importlib.util.module_from_spec(entry_spec)
        with patch.dict(sys.modules, modules):
            entry_spec.loader.exec_module(entry)
        core.Joint.make_joints_dict.return_value = ({}, 'Successfully create URDF file')
        core.Joint.partition_skipped_joints.return_value = ([], [])
        design = types.SimpleNamespace(rootComponent=types.SimpleNamespace(name='robot'),
                                       allComponents=[])
        ui = Mock()
        app = types.SimpleNamespace(userInterface=ui, activeProduct=design)
        for stage in ('copy', 'export'):
            with self.subTest(stage=stage), \
                    patch.object(entry.adsk.core, 'Application', Mock(get=lambda: app), create=True), \
                    patch.object(entry.adsk.fusion, 'Design', Mock(cast=lambda p: p), create=True), \
                    patch.object(entry.os, 'mkdir'), \
                    patch.multiple(utils, file_dialog=Mock(return_value='unused'),
                                   make_runtime_identity=Mock(return_value={'run': 'test'}),
                                   validate_occurrence_link_names=Mock(),
                                   link_occurrence_map=Mock(return_value={'base_link': object()}),
                                   visible_geometry_link_names=Mock(return_value={'base_link'}),
                                   copy_package=Mock(), update_cmakelists=Mock(),
                                   update_package_xml=Mock()), \
                    patch.object(utils, 'write_runtime_status') as status, \
                    patch.object(utils, 'copy_occs') as copy:
                if stage == 'copy':
                    def fail_copy(*args):
                        try:
                            raise RuntimeError('original copy failure')
                        finally:
                            utils.delete_occs([self.occ('copy-temp', False)])
                    copy.side_effect = fail_copy
                else:
                    copy.return_value = [self.occ('export-temp', False)]
                    core.Link.make_inertial_dict.side_effect = RuntimeError('original export failure')
                entry.run(None)
                message = ui.messageBox.call_args.args[0]
                self.assertIn('original ' + stage + ' failure', message)
                self.assertIn('deleteMe returned False', message)
                self.assertEqual(status.call_args.args[2:], ('failed', message))


if __name__ == '__main__':
    unittest.main()
