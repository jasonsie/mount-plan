import copy
import json
import sys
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


if __name__ == '__main__':
    unittest.main()
