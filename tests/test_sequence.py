"""Synthetic episode tests. No workspaces, platforms or user files are opened."""
from copy import deepcopy
from itertools import product
import json
from unittest import TestCase

from studio.sequence import plan


def shot(n, seconds=None, join='cut', **fields):
    return dict(id=f'S{n:02}', seconds=seconds, join=join, **fields)


def codes(result):
    return [(x['shot'], x['level'], x['code']) for x in result['issues']]


class SequenceTests(TestCase):
    def test_empty_and_untimed_are_different(self):
        result = plan([])
        self.assertEqual((result['clips'], result['issues'], result['impact'], result['totalSeconds']),
                         ([], [], {}, 0))
        rows = [shot(1, 3.2), {'id': '未定'}, shot(2, 1.8)]
        result = plan(rows)
        self.assertIsNone(result['totalSeconds'])
        self.assertEqual(result['knownSeconds'], 5)
        self.assertEqual([c['seconds'] for c in result['clips']], [3.2, None, 1.8])
        self.assertEqual(result['clips'][1]['spans'][0],
                         dict(shot='未定', start=0, end=None, refs=[]))
        self.assertEqual(codes(result), [('未定', 'block', 'duration_missing')])
        self.assertIsNone(result['timing'][1]['speechSeconds'])
        self.assertIsNone(result['timing'][1]['minimumSeconds'])

    def test_decimal_editorial_times_are_conserved(self):
        result = plan([shot(1, .1), shot(2, .2), shot(3, .3)], .3)
        self.assertEqual(result['totalSeconds'], .6)
        self.assertEqual([c['seconds'] for c in result['clips']], [.3, .3])
        self.assertEqual([(s['start'], s['end']) for c in result['clips'] for s in c['spans']],
                         [(0, .1), (.1, .3), (0, .3)])
        self.assertEqual(result['issues'], [])
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_prefer_complete_actions_over_filling_the_first_clip(self):
        rows = [shot(1, 6), shot(2, 4, exit='桌角'), shot(3, 4, 'continue', entry='桌角。')]
        result = plan(rows, 10)
        self.assertEqual([c['shots'] for c in result['clips']], [['S01'], ['S02', 'S03']])
        self.assertEqual(result['issues'], [])
        rows[2]['seconds'] = 7
        result = plan(rows, 10)
        self.assertEqual([c['seconds'] for c in result['clips']], [10, 7])
        self.assertEqual(codes(result), [('S03', 'warning', 'continue_split')])
        self.assertEqual(result['clips'][1]['dependsOn'], [])

    def test_reduce_orphans_without_cutting_through_a_continuous_action(self):
        rows = [shot(1, 1), shot(2, 4), shot(3, 7), shot(4, 1)]
        self.assertEqual([c['seconds'] for c in plan(rows)['clips']], [5, 8])
        rows[2].update(join='continue', entry='原地')
        rows[1].update(exit='原地')
        clips = plan(rows)['clips']
        self.assertEqual(len(clips), 2)
        self.assertTrue(any({'S02', 'S03'}.issubset(c['shots']) for c in clips))

    def test_never_trim_a_single_take_or_fill_a_missing_one(self):
        rows = [shot(1, 5), shot(2, 23.5, dialogue='我要回家。', speaker='小海'), shot(3, 3),
                shot(4, dialogue='等我回来', speaker='小海'), shot(5, 4)]
        original = deepcopy(rows)
        result = plan(rows)
        self.assertEqual(result['limit'], 12)
        self.assertEqual([c['seconds'] for c in result['clips']], [5, 23.5, 3, None, 4])
        self.assertEqual(codes(result), [('S02', 'block', 'duration_over'), ('S04', 'block', 'duration_missing')])
        self.assertEqual(result['timing'][3]['minimumSeconds'], 2)
        self.assertEqual(rows, original)
        self.assertEqual(plan(rows), result)

    def test_tail_impact_stops_at_an_independent_clip_even_with_shared_references(self):
        fields = dict(entry='门口', exit='门口', refs=[dict(key='共享场景')])
        rows = [shot(1, 3, **fields), shot(2, 3, **fields), shot(3, 2, 'tail', **fields),
                shot(4, 3, 'tail', **fields), shot(5, 3, **fields), shot(6, 3, 'separate', **fields),
                shot(7, 2, 'tail', **fields)]
        result = plan(rows)
        self.assertEqual([c['dependsOn'] for c in result['clips']],
                         [[], ['C01'], ['C02'], [], ['C04']])
        affected = result['impact']
        self.assertEqual(affected['S02'], dict(direct=['C01'], downstream=['C02', 'C03'],
                                              shots=['S01', 'S02', 'S03', 'S04', 'S05']))
        self.assertEqual(affected['S03']['shots'], ['S03', 'S04', 'S05'])
        self.assertEqual(affected['S04']['downstream'], [])
        self.assertEqual(affected['S06']['downstream'], ['C05'])
        self.assertEqual(affected['S07']['downstream'], [])
        self.assertEqual(result['issues'], [])

    def test_boundary_checks_are_advice_not_image_verdicts(self):
        rows = [shot(1, 2, 'tail', exit='左手提灯'), shot(2, 3, 'tail', entry='右手提灯'),
                shot(3, 1, 'continue', entry='栏杆边', exit='墙边'),
                shot(4, 2, 'separate', entry='走廊')]
        result = plan(rows)
        self.assertEqual(result['clips'][0]['dependsOn'], [])
        self.assertEqual(codes(result), [('S01', 'block', 'tail_missing'),
                                         ('S02', 'warning', 'match_check'),
                                         ('S03', 'warning', 'match_missing')])
        self.assertIn('S01', result['issues'][1]['message'])
        self.assertEqual(codes(plan([shot(1, 1, 'continue')])), [('S01', 'warning', 'continue_first')])

    def test_scene_change_honors_director_choices(self):
        rows = [shot(1, 2, scene='街道'), shot(2, 3, scene='车站', exit='闸门'),
                shot(3, 2, 'continue', scene='站台', entry='闸门')]
        result = plan(rows)
        self.assertEqual([c['shots'] for c in result['clips']], [['S01'], ['S02', 'S03']])
        self.assertEqual(codes(result), [('S03', 'warning', 'scene_change')])

    def test_untagged_cuts_never_bridge_two_named_scenes_or_assign_a_scene(self):
        rows = [shot(1, 2, scene='街道'), shot(2, 2), shot(3, 2, scene='   '),
                shot(4, 2, scene='码头'), shot(5, 2), shot(6, 2, scene='码头')]
        before = deepcopy(rows)
        result = plan(rows)
        self.assertEqual([c['shots'] for c in result['clips']], [['S01','S02','S03'], ['S04','S05','S06']])
        self.assertEqual(result['issues'], [])
        self.assertNotIn('S04', result['impact']['S01']['shots'])
        self.assertEqual(rows, before)
        rows[1]['join'] = 'separate'
        self.assertEqual([c['shots'] for c in plan(rows)['clips']], [['S01'], ['S02','S03','S04','S05','S06']])

    def test_explicit_continuity_over_an_untagged_shot_still_warns_about_scene_change(self):
        for join in ('continue', 'tail'):
            rows = [shot(1, 2, scene='室内'), shot(2, 2, exit='门把手'),
                    shot(3, 2, join, scene='码头', entry='门把手')]
            result = plan(rows)
            self.assertEqual(codes(result), [('S03', 'warning', 'scene_change')])
            self.assertIn('未填', result['issues'][0]['message'])
            if join == 'tail':
                self.assertEqual(result['clips'][1]['dependsOn'], ['C01'])
                self.assertEqual(result['impact']['S01']['downstream'], ['C02'])
            else:
                self.assertEqual(len(result['clips']), 1)

    def test_specific_join_observations_only_when_each_side_is_unambiguous(self):
        for end, start, cue in [('右手捏住信封', '左手仍持信封', '换手'),
                                ('她望向画面左侧', '她看向右边', '视线方向'),
                                ('站在画面右侧', '站在画面左侧', '移动路线'),
                                ('右手提灯，左手拿信', '左手拿信', '描述不同')]:
            result = plan([shot(1, 2, exit=end), shot(2, 3, 'tail', entry=start)])
            self.assertEqual(codes(result), [('S02', 'warning', 'match_check')])
            self.assertIn(cue, result['issues'][0]['message'])

    def test_shot_size_and_role_questions_do_not_rewrite_the_plan(self):
        rows = [shot(1, 2, camera='固定机位', exit='门前', scale='全景'),
                shot(2, 3, 'continue', camera='固定', entry='门前', scale='近景',
                     speaker='小雨', listener='小雨', dialogue='下雨了。')]
        result = plan(rows)
        self.assertEqual(codes(result), [('S02', 'warning', 'speaker_listener'),
                                         ('S02', 'warning', 'scale_change')])
        self.assertEqual(result['clips'][0]['shots'], ['S01', 'S02'])
        rows[1].update(camera='前推', listener='阿明')
        self.assertEqual(plan(rows)['issues'], [])

    def test_reference_indices_track_first_appearance_per_clip_and_per_shot_purpose(self):
        prop = dict(key='lamp-v2', role='道具', extract='灯罩形状', ignore='色温', token='private')
        face = dict(key='keeper', role='人物', extract='五官', ignore='服装')
        rows = [shot(1, 3, refs=[prop, face]),
                shot(2, 3, refs=[face, dict(prop, extract='红漆')]),
                shot(3, 3, 'separate', refs=[face, prop])]
        result = plan(rows)
        a, b = result['clips']
        self.assertEqual(a['refs'], [dict(key='lamp-v2', index=1, shots=['S01', 'S02']),
                                     dict(key='keeper', index=2, shots=['S01', 'S02'])])
        self.assertEqual([x['index'] for x in a['spans'][1]['refs']], [2, 1])
        self.assertEqual(a['spans'][1]['refs'][1]['extract'], '红漆')
        self.assertEqual(b['refs'][0], dict(key='keeper', index=1, shots=['S03']))
        self.assertEqual(b['spans'][0]['refs'][1]['ignore'], '色温')
        self.assertNotIn('private', str(result))
        self.assertEqual(result['issues'], [])

    def test_missing_and_duplicate_keys_do_not_create_fictitious_assets(self):
        result = plan([shot(1, 4, refs=[{'key': ''}, {'key': 'sky'}, {'key': 'sky'}, {'key': 'sea'}])])
        self.assertEqual(codes(result), [('S01', 'block', 'reference_missing'),
                                         ('S01', 'block', 'reference_duplicate')])
        self.assertEqual([(r['index'], r['key']) for r in result['clips'][0]['refs']],
                         [(1, 'sky'), (2, 'sea')])

    def test_speech_and_action_overlap_then_serial_action_and_reaction(self):
        line = '等潮水退去我再寄出这封信给你'
        words = dict(dialogue=line, speaker='邮递员', listener='乘客', action='放下包裹')
        rows = [shot(1, 4, actionSeconds=3, reactionSeconds=.8, **words),
                shot(2, 7, actionSeconds=6, reactionSeconds=.6, afterSeconds=.4, **words),
                shot(3, 3, actionSeconds=2, reactionSeconds=.8),
                shot(4, 2, afterSeconds=0)]
        result = plan(rows)
        a, b, c, d = result['timing']
        self.assertEqual((a['speechChars'], a['speechSeconds'], a['minimumSeconds']), (14, 4, 5))
        self.assertEqual((b['speechSeconds'], b['minimumSeconds']), (4, 7))
        self.assertEqual((c['speechSeconds'], c['minimumSeconds']), (None, 3))
        self.assertIsNone(d['minimumSeconds'])
        self.assertEqual(codes(result), [('S01', 'warning', 'timing_short')])
        self.assertEqual(result['totalSeconds'], 16)

    def test_punctuation_combines_breaths_and_missing_speaker_is_visible(self):
        result = plan([shot(1, 4, dialogue='“等，等我……好吗？！”'), shot(2, 2, dialogue='……', speaker='旁白')])
        a, b = result['timing']
        self.assertEqual((a['speechChars'], a['pauseSeconds'], a['speechSeconds']), (5, 1.5, 2.93))
        self.assertIsNone(b['speechSeconds'])
        self.assertEqual(codes(result), [('S01', 'warning', 'speaker_missing'),
                                         ('S02', 'warning', 'dialogue_unclear')])

    def test_malformed_values_cannot_create_ambiguous_timeline(self):
        for rows in (None, {}, [None], [{}], [dict(id='')], [dict(id=' S ')], [dict(id=0)],
                     [shot(1), shot(1)], [shot(1, 1, 'unknown')], [shot(1, 1, refs='x')],
                     [shot(1, 1, refs=['v2'])], [shot(1, 2, refs=[{'key': 8}])],
                     [shot(1, 1, dialogue=True)], [shot(1, 1, reactionSeconds=-1)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                plan(rows)
        for value in (0, -2, True, '10', [], {}, float('nan'), float('inf'), 10**800):
            with self.subTest(value=value), self.assertRaises(ValueError):
                plan([shot(1, value)])
            with self.subTest(cap=value), self.assertRaises(ValueError):
                plan([], value)
        with self.assertRaises(ValueError):
            plan([], None)

    def test_grouping_matches_exhaustive_choices_on_five_shot_episodes(self):
        # Test all 512 combinations against every legal placement of a clip boundary.
        cuts = [[i + 1 for i, split in enumerate(mask) if split]
                for mask in product((False, True), repeat=4)]
        for times in product((2, 4), repeat=5):
            legal = [parts for parts in cuts if all(sum(times[i:j]) <= 6
                     for i, j in zip([0] + parts, parts + [5]))]
            for modes in product(('cut', 'continue'), repeat=4):
                joins = ('cut',) + modes
                rows = [shot(i, t, joins[i], entry='A', exit='A') for i, t in enumerate(times)]
                clips = plan(rows, 6)['clips']
                best = min((sum(joins[i] == 'continue' for i in part), len(part) + 1) for part in legal)
                breaks = {c['shots'][0] for c in clips[1:]}
                actual = (sum(r['id'] in breaks and r['join'] == 'continue' for r in rows), len(clips))
                self.assertEqual(actual, best)
                self.assertEqual([sid for c in clips for sid in c['shots']], [r['id'] for r in rows])
                self.assertTrue(all(c['seconds'] <= 6 for c in clips))
