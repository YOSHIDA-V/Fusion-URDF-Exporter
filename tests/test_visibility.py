"""Visibility contracts using explicit Fusion-like visibility and context."""

import types
import unittest
from unittest.mock import patch

from test_export_logic import Collection, FusionJoint, Joint, Link, Occurrence, Root, utils


def visible_body(visible=True):
    return types.SimpleNamespace(isVisible=visible, assemblyContext=None)


class UnreadableVisibility:
    @property
    def isVisible(self):
        raise RuntimeError('Fusion visibility unavailable')


class VisibilityTests(unittest.TestCase):
    def occurrence(self, name, visible=True, children=None):
        return Occurrence(name.split('+')[-1].split(':')[0], name,
                          bodies=[visible_body()], children=children, visible=visible)

    def test_all_three_visibility_helpers_reject_unreadable_and_missing_state(self):
        for helper in (utils.is_visible, Joint._is_visible, Link._is_visible):
            for item in (UnreadableVisibility(), object(), None):
                with self.subTest(helper=helper.__module__, item=type(item).__name__):
                    self.assertFalse(helper(item))

    def test_assembly_context_ancestors_cannot_be_overridden_by_local_visibility(self):
        for parent in (visible_body(False), UnreadableVisibility()):
            item = types.SimpleNamespace(isVisible=True, assemblyContext=parent)
            for helper in (utils.is_visible, Joint._is_visible, Link._is_visible):
                with self.subTest(helper=helper.__module__, parent=type(parent).__name__):
                    self.assertFalse(helper(item))

    def test_visible_proxy_keeps_its_own_state_not_the_native_definition(self):
        item = types.SimpleNamespace(isVisible=True, assemblyContext=visible_body(),
                                     nativeObject=visible_body(False))
        self.assertTrue(utils.is_visible(item))

    def test_unreadable_assembly_context_is_not_visible(self):
        class BadContext:
            isVisible = True

            @property
            def assemblyContext(self):
                raise RuntimeError('Fusion context unavailable')

        self.assertFalse(utils.is_visible(BadContext()))

    def test_hidden_occurrence_does_not_supply_direct_or_descendant_bodies(self):
        child = self.occurrence('hidden:1+child:1')
        hidden = self.occurrence('hidden:1', False, [child])
        for helper in (utils.direct_visible_bodies, utils.visible_bodies,
                       utils.grouped_visible_bodies):
            with self.subTest(helper=helper.__name__):
                self.assertEqual(helper(hidden), [])

    def test_body_visibility_errors_do_not_export_geometry(self):
        part = self.occurrence('part:1')
        part.bRepBodies = Collection([UnreadableVisibility(), object(), visible_body(False)])
        self.assertEqual(utils.export_link_sources(Root([part])), [])

    def test_hidden_or_unreadable_base_is_structural_only(self):
        for unreadable in (False, True):
            child = self.occurrence('base_link:1+child:1')
            base = self.occurrence('base_link:1', False, [child])
            if unreadable:
                del base.isVisible
            root = Root([base])
            self.assertEqual(utils.link_occurrence_map(root), {'base_link': base})
            self.assertEqual(utils.validate_occurrence_link_names(root), {})
            self.assertEqual(utils.export_link_sources(root), [])
            self.assertEqual(utils.visible_geometry_link_names(root), set())
            self.assertEqual(utils.visible_direct_body_link_names(root), set())
            with patch.object(Link, '_inertial_entry_from_occurrence') as entry:
                inertial, _ = Link.make_inertial_dict(root, Joint.SUCCESS_MSG)
            self.assertEqual(inertial, {})
            entry.assert_not_called()

    def test_visible_base_wins_over_structural_fallback_in_both_orders(self):
        for state in ('hidden', 'missing', 'unreadable'):
            fallback = Occurrence('base_link', 'base_link:1', bodies=['h'], visible=False)
            if state == 'missing':
                del fallback.isVisible
            elif state == 'unreadable':
                class UnreadableBase(UnreadableVisibility):
                    pass

                replacement = UnreadableBase()
                replacement.__dict__.update(fallback.__dict__)
                fallback = replacement
            visible = Occurrence('base_link (4)', 'base_link (4):1', bodies=['v'])
            for occurrences in ([fallback, visible], [visible, fallback]):
                with self.subTest(state=state, fallback_first=occurrences[0] is fallback):
                    root = Root(occurrences)
                    self.assertEqual(utils.validate_occurrence_link_names(root),
                                     {'base_link': ['base_link (4):1']})
                    self.assertEqual(utils.link_occurrence_map(root), {'base_link': visible})
                    sources = utils.export_link_sources(root)
                    self.assertEqual(len(sources), 1)
                    self.assertIs(sources[0]['occurrence'], visible)
                    self.assertEqual(sources[0]['export_name'], 'base_link')
                    self.assertEqual(sources[0]['bodies'], ['v'])

    def test_top_level_without_readable_path_keeps_name_fallback(self):
        class UnreadablePath:
            @property
            def fullPathName(self):
                raise RuntimeError('Fusion path unavailable')

        for missing in (True, False):
            part = self.occurrence('part:1')
            del part.fullPathName
            if not missing:
                replacement = UnreadablePath()
                replacement.__dict__.update(part.__dict__)
                part = replacement
            root = Root([part])
            self.assertEqual(utils.link_occurrence_map(root), {'part': part})
            self.assertEqual([entry['export_name'] for entry in utils.export_link_sources(root)],
                             ['part'])

    def test_no_nested_candidates_does_not_walk_the_tree_again(self):
        root = Root([self.occurrence('part:1')])
        with patch.object(utils, 'visible_occurrences', side_effect=AssertionError('extra walk')):
            self.assertEqual(set(utils.link_occurrence_map(root)), {'part'})

    def test_hidden_ancestor_prunes_nested_link_and_inertial_candidates(self):
        child = self.occurrence('hidden:1+child:1')
        hidden = self.occurrence('hidden:1', False, [child])
        base = self.occurrence('base_link:1')
        root = Root([base, hidden])
        self.assertEqual(utils.visible_direct_body_link_names(root), {'base_link'})
        self.assertEqual(utils.visible_geometry_link_names(root), {'base_link'})
        with patch.object(Link, '_inertial_entry_from_occurrence', return_value={}) as entry:
            inertial, _ = Link.make_inertial_dict(root, Joint.SUCCESS_MSG)
        self.assertEqual(set(inertial), {'base_link'})
        self.assertEqual(entry.call_count, 1)

    def test_hidden_intermediate_ancestor_cannot_reappear_as_a_moving_link(self):
        from test_export_logic import RevoluteMotion

        moving = self.occurrence('assembly:1+hidden:1+moving:1')
        anchor = self.occurrence('assembly:1+hidden:1+anchor:1')
        hidden = self.occurrence('assembly:1+hidden:1', False, [moving, anchor])
        assembly = self.occurrence('assembly:1', children=[hidden])
        base = self.occurrence('base_link:1')
        root = Root([base, assembly], joints=[
            FusionJoint('external', anchor, base),
            FusionJoint('internal', moving, anchor, motion=RevoluteMotion()),
        ])
        self.assertEqual(set(utils.link_occurrence_map(root)), {'base_link', 'assembly'})
        self.assertEqual({entry['export_name'] for entry in utils.export_link_sources(root)},
                         {'base_link', 'assembly'})
        joints, _ = Joint.make_joints_dict(root, Joint.SUCCESS_MSG)
        self.assertEqual([entry['child'] for entry in joints.values()
                          if not entry.get('skip_from_urdf')], ['assembly'])

    def test_visible_geometry_and_joint_glyph_behavior_are_preserved(self):
        base = self.occurrence('base_link:1')
        part = self.occurrence('part:1')
        joint = FusionJoint('connection', part, base)
        joint.isVisible = False
        root = Root([base, part], joints=[joint])
        self.assertEqual({entry['export_name'] for entry in utils.export_link_sources(root)},
                         {'base_link', 'part'})
        joints, message = Joint.make_joints_dict(root, Joint.SUCCESS_MSG)
        self.assertEqual(message, Joint.SUCCESS_MSG)
        self.assertEqual(Joint.partition_skipped_joints(joints), ([], []))
        self.assertEqual(next(iter(joints.values()))['child'], 'part')


if __name__ == '__main__':
    unittest.main()
