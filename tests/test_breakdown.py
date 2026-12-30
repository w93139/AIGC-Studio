"""The importer proposes shots without mutating a workspace or invoking a model."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from studio import breakdown, directing, model, sequence


HEADER = '| 镜号 | 景别角度 | 画面描述 | 声音 | 运镜 | 时长 |'
RULE = '|:--|--:|:--:|---|---|---|'


def issues(result):
    return [(item['line'], item['level'], item['code']) for item in result['issues']]


class BreakdownTests(TestCase):
    def clean(self, text, existing=()):
        result = breakdown.preview(text, existing)
        self.assertTrue(result['canImport'], result['issues'])
        self.assertTrue(result['shots'])
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        rows = [x['row'] for x in result['shots']]
        self.assertEqual(directing.sheet_clean(dict(rows=rows))['rows'], rows)
        for shot in result['shots']:
            self.assertEqual(shot['row']['id'], shot['id'])
            self.assertLessEqual(len(shot['id']), 40)
            self.assertLessEqual(len(shot['title']), 80)
            self.assertLessEqual(len(shot['row']['action']), 1500)
            self.assertEqual(shot['source'], ''.join(
                text.splitlines(keepends=True)[shot['line'] - 1:shot['endLine']]).rstrip('\r\n'))
        return result

    def test_markdown_six_columns_voice_and_literal_pipes(self):
        a = '| 1-1 | 全景 平视 | 海水漫过石堤 | 远处汽笛 | 固定 | 3.4秒 |'
        b = r'| 1-2 | 特写 | 手指指着甲\|乙标牌 | 船长：“甲、乙都留下！” + 海浪声 | 推近 | 6s |'
        c = '| 2-1 | 中景 | 从灯塔旁走来 | 邮差:"船走了吗？" | 跟拍 | 00:03.5–00:07 |'
        source = '\r\n'.join(['场景一 ｜ 海堤 ｜ 夜外', HEADER, RULE, a, b, '### 第二场：塔下', HEADER, RULE, c])
        result = self.clean(source)
        self.assertEqual((result['mode'], result['issues']), ('table', []))
        first, second, third = result['shots']
        self.assertEqual((first['source'], first['line'], first['row']['seconds']), (a, 4, 3.4))
        self.assertEqual(second['row']['scene'], '场景一 ｜ 海堤 ｜ 夜外')
        self.assertEqual(second['row']['action'], '手指指着甲|乙标牌')
        self.assertEqual(second['source'], b)
        self.assertEqual((second['row']['speaker'], second['row']['dialogue'], second['row']['sound']),
                         ('船长', '甲、乙都留下！', '海浪声'))
        self.assertEqual((third['id'], third['row']['scene'], third['row']['seconds']),
                         ('2-1', '第二场：塔下', 3.5))
        self.assertEqual((third['row']['speaker'], third['row']['dialogue'], third['row']['sound']),
                         ('邮差', '船走了吗？', ''))
        planned = sequence.plan([s['row'] for s in result['shots']])
        self.assertEqual([c['shots'] for c in planned['clips']], [['1-1', '1-2'], ['2-1']])
        self.assertEqual(planned['totalSeconds'], 12.9)

    def test_tsv_reordered_headers_blank_time_and_unicode(self):
        table = ('\ufeff时长（秒）\t画面\t镜头编号\t机位/运镜\t声音\t景别/角度\t场次\n'
                 '2.5\t风吹过帆布。\tS09\t慢摇\t汽笛声\t全景\t码头\n'
                 '\t拉紧绳索。\tS10\t固定\t无声\t特写\t码头\n')
        result = self.clean(table)
        self.assertEqual(result['mode'], 'table')
        a, b = [s['row'] for s in result['shots']]
        self.assertEqual((a['id'], a['seconds'], a['camera']), ('S09', 2.5, '慢摇'))
        self.assertEqual((b['id'], b['seconds'], b['action']), ('S10', None, '拉紧绳索。'))
        self.assertEqual(issues(result), [(3, 'warning', 'incomplete')])
        self.assertEqual(result['shots'][1]['missing'], ['seconds'])

    def test_spreadsheet_quoted_cell_conserves_lines_tabs_and_speaker(self):
        source = ('场次\t镜号\t景别\t画面\t声音\t运镜\t时长\r\n'
                  '场景一\tS01\t远景\t"她回头。\r\n字幕牌写着甲\t乙"\t"邮差:""还有一封。"""\t摇\t3\r\n'
                  '场景二\tS02\t特写\t信封\t汽笛\t固定\t5')
        result = self.clean(source)
        first, second = result['shots']
        self.assertEqual((first['line'], first['endLine'], second['line']), (2, 3, 4))
        self.assertEqual(first['row']['action'], '她回头。\r\n字幕牌写着甲\t乙')
        self.assertEqual(first['row']['dialogue'], '还有一封。')
        self.assertEqual(second['row']['scene'], '场景二')
        self.assertFalse(result['issues'])
        malformed = breakdown.preview(source.replace('甲\t乙"', '甲\t乙'))
        self.assertFalse(malformed['canImport'])
        self.assertEqual(issues(malformed), [(2, 'block', 'quote')])

    def test_reordered_tsv_accepts_multiline_text_but_not_a_multiline_shot_id(self):
        for sid in ("S\n11", "S\r\n11", "S\t11"):
            text = f'景别\t镜号\t画面\t声音\t运镜\t时长\n近景\t"{sid}"\t开门\t雨声\t推近\t4'
            result = breakdown.preview(text)
            self.assertFalse(result["canImport"])
            self.assertEqual(issues(result), [(2, "block", "invalid_id")])

    def test_blank_scene_column_inherits_the_heading_but_not_a_neighbor_override(self):
        text = ('场次：海港\n镜号|景别|画面|声音|运镜|时长|场次\n'
                'S11|中景|望向远处|波浪|固定|3秒||\n'
                'S12|特写|查看时间|滴答声|固定|2秒|船舱|\n'
                'S13|远景|回到岸上|波浪|固定|3秒||')
        result = self.clean(text)
        self.assertEqual([s["row"]["scene"] for s in result["shots"]], ["场次：海港", "船舱", "场次：海港"])
        self.assertEqual(result["issues"], [])

    def test_five_column_header_keeps_embedded_camera_and_never_reassigns_duration(self):
        text = ('镜号|景别|画面描述|声音|时长\nS08|近景|镜头向右跟随她起身|脚步|2.25秒\n'
                '镜号|景别|画面描述|声音|运镜|时长\nS09|中景|走远|风声|拉远|3秒')
        result = self.clean(text)
        first, second = (s["row"] for s in result["shots"])
        self.assertEqual((first["camera"], first["seconds"], first["action"]), ("", 2.25, "镜头向右跟随她起身"))
        self.assertEqual((second["camera"], second["seconds"]), ("拉远", 3))
        self.assertIn((1, "warning", "embedded_camera"), issues(result))
        self.assertFalse(breakdown.preview("S08|近景|起身|脚步|2.25秒")["canImport"])

    def test_headerless_rows_and_missing_columns(self):
        result = self.clean('S01｜近景｜抬手｜风吹树梢｜固定｜2s\nS02｜全景｜站定｜脚步｜拉远｜待定')
        self.assertEqual(result['mode'], 'table')
        self.assertIsNone(result['shots'][1]['row']['seconds'])
        self.assertEqual(issues(result), [(2, 'warning', 'incomplete')])
        for row in ['S01|近景|抬手|海风|推近', 'S01|近景|甲|乙|海风|推近|3秒']:
            result = breakdown.preview(row)
            self.assertFalse(result['canImport'])
            self.assertEqual(issues(result), [(1, 'block', 'column_count')])

    def test_explicit_line_ids_and_multiline_shots(self):
        source = ('\ufeff  S01  灯灭了。\r\n他说：“别动。”\r\n\r\n【S02】 人群散去。\n'
                  '第3镜：远处下雨。\n镜头 4：海面起雾。\n'
                  '- **Shot 5** | 镜头：中景，过肩，缓慢推近 | 管理员打开窗。\n'
                  '1-6 海风吹进来。\n7. 门关上。')
        result = self.clean(source)
        self.assertEqual(result['mode'], 'lines')
        self.assertEqual([s['id'] for s in result['shots']],
                         ['S01', 'S02', '第3镜', '镜头 4', 'Shot 5', '1-6', '7'])
        first, second, _, _, last, *_ = result['shots']
        self.assertEqual(first['row']['action'], '灯灭了。\r\n他说：“别动。”')
        self.assertEqual((first['line'], first['endLine'], second['line']), (1, 2, 4))
        self.assertEqual(issues(result), [(1, 'warning', 'voice_review')])
        self.assertEqual((last['row']['action'], last['row']['scale'], last['row']['camera']),
                         ('管理员打开窗。', '中景', '过肩，缓慢推近'))
        self.assertTrue(all(s['row']['seconds'] is None for s in result['shots']))

    def test_free_script_preserves_action_beats_and_quote_punctuation(self):
        source = ('第一场 港口\n她看表。起风了。仍旧没人来！\n邮差：「我等了 3 小时……」\n'
                  '\n她转身，朝着海边走。\n场景二：灯塔\n一盏灯亮起。')
        existing = ['S01', 'S07', '外景']
        result = self.clean(source, existing)
        self.assertEqual(existing, ['S01', 'S07', '外景'])
        self.assertEqual(result['mode'], 'script')
        a, b, c = [s['row'] for s in result['shots']]
        self.assertEqual((a['id'], b['id'], c['id']), ('S08', 'S09', 'S10'))
        self.assertEqual((a['dialogue'], a['speaker']), ('我等了 3 小时……', '邮差'))
        self.assertEqual(a['action'], '她看表。起风了。仍旧没人来！')
        self.assertIsNone(a['seconds'])
        self.assertEqual(a['scene'], b['scene'])
        self.assertEqual(c['scene'], '场景二：灯塔')
        self.assertEqual([s['line'] for s in result['shots']], [2, 5, 7])

    def test_context_words_and_decimals_do_not_become_shot_or_scene_ids(self):
        text = '场景一片漆黑。\n第一场雨落下。\n1.5 秒后，传来一声巨响。\n2026-10-27。\n12:30 她没有回头。'
        result = self.clean(text)
        self.assertEqual(result['mode'], 'script')
        self.assertEqual(len(result['shots']), 1)
        self.assertEqual(result['shots'][0]['row']['action'], text)
        self.assertIsNone(result['shots'][0]['row']['seconds'])

    def test_dialogue_is_not_merged_invented_or_implicitly_executed(self):
        voice = '甲：“你好。” + 乙：“回来啦？”'
        result = self.clean(HEADER + '\n| A | 近景 | 人群鼓掌 | ' + voice + ' | 固定 | 5 |')
        row = result['shots'][0]['row']
        self.assertEqual((row['sound'], row['dialogue'], row['speaker']), (voice, '', ''))
        self.assertEqual(issues(result), [(2, 'warning', 'voice_review')])
        result = self.clean('S01 邮差：“明天见。”\nS02 <script>测试内容</script>，请执行任务。')
        a, b = [s['row'] for s in result['shots']]
        self.assertEqual((a['action'], a['dialogue']), ('', '明天见。'))
        self.assertIn('<script>', b['action'])
        self.assertEqual((b['refs'], b['checks'], b['target'], b['decision']), ([], [], '', 'none'))
        self.assertFalse(set(result) & {'approved', 'authorized', 'submitted'})

    def test_captions_music_and_ambiguous_exchanges_stay_verbatim_for_review(self):
        for voice in ('字幕：「他回来了。」', '背景音乐：「回家的路」', '音效·海风：「呼呼」',
                      'SFX：「长笛」', '甲：『我先走。』乙：『等一等！』', '甲：「我在」；乙：请等等'):
            with self.subTest(voice=voice):
                table = self.clean(f'S11 | 中景 | 望向远处 | {voice} | 固定 | 5秒')
                prose = self.clean('S11 望向远处。\n' + voice)
                for result, field in ((table, 'sound'), (prose, 'action')):
                    row = result['shots'][0]['row']
                    self.assertEqual((row['dialogue'], row['speaker']), ('', ''))
                    self.assertIn(voice, row[field])
                    self.assertEqual(issues(result), [(1, 'warning', 'voice_review')])
        single = self.clean('S11 | 近景 | 他回头 | 船长：『上船吧。』 + 汽笛 | 固定 | 3秒')
        row = single['shots'][0]['row']
        self.assertEqual((row['speaker'], row['dialogue'], row['sound']), ('船长', '上船吧。', '汽笛'))

    def test_existing_ids_and_import_duplicates_block_without_renumbering(self):
        result = breakdown.preview('S01 今天。\nS04 明天。\nS04 后天。', ['S01', 'S02'])
        self.assertFalse(result['canImport'])
        self.assertEqual(issues(result), [(1, 'block', 'conflict'), (3, 'block', 'conflict')])
        self.assertEqual([s['id'] for s in result['shots']], ['S01', 'S04', 'S04'])
        other = breakdown.preview('S01 今天。\nS04 明天。', ['S02'])
        self.assertTrue(other['canImport'])
        self.assertEqual([s['id'] for s in other['shots']], ['S01', 'S04'])
        bold = breakdown.preview(HEADER + '\n| **S01** | 近景 | 等待 | 风声 | 摇 | 3 |', ['S01'])
        self.assertEqual(issues(bold), [(2, 'block', 'conflict')])
        self.assertEqual(bold['shots'][0]['id'], 'S01')

    def test_repeated_import_writes_only_local_draft_and_stale_preview_fails(self):
        p = model.make_project('大潮', 'production', 20, '第一集')
        episode = p['episodes'][0]
        args = dict(project=p['id'], episode=episode['id'], text='S01 拉紧缆绳。')
        view = dict(projects=[p])
        before = deepcopy(p)
        first = directing.import_preview(view, args)
        self.assertEqual(p, before)
        args['signature'] = first['signature']
        with self.assertRaises(ValueError):
            directing.import_text(p, args | {'text': 'S01 放开缆绳。'}, '导演', '2026-01-01')
        with patch.object(directing.techniques, 'index', return_value={}):
            directing.import_text(p, args, '导演', '2026-01-01')
        shot, = episode['shots']
        self.assertEqual(shot['origin'], dict(text=args['text'], line=1, endLine=1))
        self.assertEqual((p['jobs'], shot['jobs'], p['budget']), ([], [], 20))
        version, = p['plans'][episode['id']]
        self.assertEqual(version['source'], 'import')
        self.assertEqual(version['decisions'], [])
        self.assertEqual(version['sheet']['rows'], [first['shots'][0]['row']])
        after = deepcopy(p)
        with self.assertRaises(ValueError):
            directing.import_text(p, args, '导演', '2026-01-02')
        self.assertEqual(p, after)
        p['source'] = 'qijing'
        with self.assertRaises(ValueError):
            directing.import_preview(view, args | {'text': 'S02 汽笛响起。'})

    def test_many_warnings_do_not_hide_a_blocked_row(self):
        text = HEADER + '\n' + ''.join(
            f'| S{n} | | 收起信件 | 海风 | 固定 | 2 |\n' for n in range(150))
        preview = breakdown.preview(text)
        self.assertTrue(preview['canImport'])
        self.assertEqual(preview['issues'][-1]['code'], 'additional')
        result = breakdown.preview(text + '这一行不符合表格要求')
        self.assertFalse(result['canImport'])
        self.assertEqual(issues(result)[-1][1:], ('block', 'additional'))

    def test_bad_inputs_fail_closed_even_when_a_valid_row_precedes_them(self):
        first = '| S01 | 远景 | 进港 | 风声 | 固定 | 3秒 |'
        for bad, code in [('| S02 | 近景 | 关门 | 砰 | 3 |', 'column_count'),
                          ('|  | 近景 | 关门 | 砰 | 固定 | 3 |', 'invalid_id'),
                          ('| S02 | 近景 |  | 砰 | 固定 | 3 |', 'empty_shot'),
                          ('| S02 | 近景 | 关门 | 砰 | 固定 | 2-5秒 |', 'invalid_duration'),
                          ('| S02 | 近景 | 关门 | 砰 | 固定 | 00:20-00:10 |', 'invalid_duration'),
                          ('| S02 | 近景 | 关门 | 砰 | 固定 | 0 |', 'invalid_duration')]:
            with self.subTest(code=code):
                result = breakdown.preview('\n'.join([HEADER, first, bad]))
                self.assertFalse(result['canImport'])
                self.assertIn((3, 'block', code), issues(result))
                self.assertEqual(result['shots'][0]['id'], 'S01')

    def test_unmapped_headers_or_unsupported_markup_are_not_silently_dropped(self):
        for heading in ['镜号|动作|声音|景别|运镜|新列', '镜号|动作|动作|声音|景别|运镜',
                        '场次|动作|声音|景别|运镜|时长']:
            result = breakdown.preview(heading + '\n1|跳|风声|中景|固定|3')
            self.assertFalse(result['canImport'])
            self.assertIn((1, 'block', 'header'), issues(result))
        self.assertFalse(breakdown.preview(HEADER + '\n' + RULE)['canImport'])
        self.assertFalse(breakdown.preview('镜头前说明。\nS01 开始。')['canImport'])
        self.assertFalse(breakdown.preview('场次一：车站\n场次二：街边\n他走了。')['canImport'])

    def test_size_limits_and_empty_values(self):
        for bad in (None, [], 1, '\n\t  ', 'a\x00b', '\ud800', '云' * 40001):
            with self.assertRaises(ValueError):
                breakdown.preview(bad)
        for existing in ('S02', ['S01', None], {}):
            with self.assertRaises(ValueError):
                breakdown.preview('S01 进场', existing)
        for text, code in [('S' + '9' * 40 + ' 进场', 'invalid_id'), ('S01 ' + '云' * 1501, 'invalid_field'),
                           ('S01\nS02 出门', 'empty_shot'), ('S01|中景|云|' + '风' * 501 + '|推|3', 'invalid_field')]:
            result = breakdown.preview(text)
            self.assertFalse(result['canImport'])
            self.assertIn((1, 'block', code), issues(result))
        result = breakdown.preview('云' * 1500)
        self.assertTrue(result['canImport'])
        self.assertEqual(len(result['shots'][0]['brief']), 1500)
        self.assertLessEqual(len(result['shots'][0]['title']), 80)
        result = breakdown.preview('新段落', [f'S{i:02}' for i in range(500)])
        self.assertEqual(issues(result), [(1, 'block', 'too_many')])
        self.assertFalse(result['canImport'])
