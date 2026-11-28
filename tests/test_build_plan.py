import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / 'skills' / 'mount-plan'
sys.path.insert(0, str(SKILL / 'scripts'))

import build_plan  # noqa: E402

EXAMPLE = json.loads((SKILL / 'assets' / 'example-xueshan.json').read_text(encoding='utf-8'))


def example():
    return build_plan.normalize(copy.deepcopy(EXAMPLE))


class ValidateTest(unittest.TestCase):
    def test_the_example_plan_is_valid(self):
        self.assertEqual(build_plan.validate(example()), [])

    def test_a_hazard_type_outside_the_fixed_list_is_refused(self):
        plan = example()
        hazard = next(h for s in plan['route']['segments'] for h in s['hazards'])
        hazard['type'] = '很陡'
        self.assertIn('不在固定清單', ' '.join(build_plan.validate(plan)))

    def test_days_must_cover_the_whole_route(self):
        plan = example()
        plan['days'] = [{'label': 'D1', 'path': [0, 7.1]}]
        self.assertIn('不符', ' '.join(build_plan.validate(plan)))


class DeriveTest(unittest.TestCase):
    def test_outbound_and_return_cover_the_same_distance(self):
        derived = build_plan.derive(example())
        length = lambda legs: round(sum(leg['b'] - leg['a'] for leg in legs), 2)
        self.assertEqual(length(derived['outs']), 10.9)
        self.assertEqual(length(derived['backs']), 10.9)

    def test_the_old_format_with_segments_inside_days_is_converted(self):
        new = example()
        segments = new['route']['segments']
        old = {key: value for key, value in new.items() if key != 'route'}
        old['days'] = [{'label': 'D1', 'segments': segments[:4]}, {'label': 'D2', 'segments': segments[4:]}]
        converted = build_plan.normalize(old)
        self.assertEqual(build_plan.validate(converted), [])
        self.assertEqual([day['path'] for day in converted['days']], [[0, 7.1], [7.1, 10.9, 0]])


class RenderTest(unittest.TestCase):
    def test_the_page_loads_nothing_from_outside(self):
        page = build_plan.render(build_plan.apply_abbr(example()))
        self.assertNotIn('http', page)
        self.assertNotIn('<script', page)

    def test_days_show_only_when_the_plan_has_them(self):
        without = build_plan.render(example())
        self.assertNotIn('class="dc"', without)
        self.assertNotIn('最晚折返', without)
        plan = example()
        plan['days'] = [{'label': 'D1', 'path': [0, 7.1], 'start': '07:00', 'turnaround': {'time': '13:30', 'rule': '未到東峰就折返'}},
                        {'label': 'D2', 'path': [7.1, 10.9, 0]}]
        self.assertEqual(build_plan.validate(plan), [])
        self.assertEqual(build_plan.render(plan).count('class="dc"'), 2)

    def test_abbreviations_replace_names_unless_turned_off(self):
        self.assertIn('雪山登山口', build_plan.render(example()))
        self.assertNotIn('雪山登山口', build_plan.render(build_plan.apply_abbr(example())))

    def test_every_overview_node_links_to_a_row_of_the_strip(self):
        page = build_plan.render(example())
        for stop in build_plan.derive(example())['nodes']:
            anchor = build_plan.kid(stop['k'])
            self.assertIn(f'href="#{anchor}"', page)
            self.assertIn(f'id="{anchor}"', page)


class PdfTest(unittest.TestCase):
    def test_pages_are_counted_and_the_page_tree_is_not(self):
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / 'two.pdf'
            pdf.write_bytes(b'<< /Type /Pages /Count 2 >> << /Type /Page >> <</Type/Page/Parent 1 0 R>>')
            self.assertEqual(build_plan.pdf_pages(pdf), 2)


class GpxTest(unittest.TestCase):
    def test_a_gpx_file_becomes_distance_and_elevation(self):
        with tempfile.TemporaryDirectory() as folder:
            gpx = Path(folder) / 'track.gpx'
            gpx.write_text('<gpx><trk><trkseg><trkpt lat="24.00" lon="121.0"><ele>100</ele></trkpt>'
                           '<trkpt lat="24.01" lon="121.0"><ele>150</ele></trkpt></trkseg></trk></gpx>')
            track = build_plan.read_gpx(gpx)
        self.assertEqual([round(km, 1) for km, _ in track], [0.0, 1.1])
        self.assertEqual([ele for _, ele in track], [100.0, 150.0])

    def test_a_track_fills_only_the_missing_elevations(self):
        plan = example()
        segments = plan['route']['segments']
        known = segments[0]['ele_from']
        segments[0]['ele_to'] = segments[1]['ele_from'] = None
        total = sum(abs(s['k_to'] - s['k_from']) for s in segments)
        track = [(km, 1000 + 100 * km) for km in (i * total / 200 for i in range(201))]
        build_plan.apply_gpx(plan, track)
        self.assertEqual(segments[0]['ele_from'], known)
        self.assertAlmostEqual(segments[0]['ele_to'], 1200, delta=10)
        self.assertEqual(segments[1]['ele_from'], segments[0]['ele_to'])


if __name__ == '__main__':
    unittest.main()
