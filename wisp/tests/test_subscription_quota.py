"""Offline subscription quota tests; no Wisp or Hermes initialization."""
import importlib.util
from pathlib import Path
import unittest


PATH = Path(__file__).resolve().parents[1] / 'extensions' / 'core' / 'subscription_quota.py'
SPEC = importlib.util.spec_from_file_location('subscription_quota', PATH)
quota = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(quota)

NOW = 1735689600  # 2025-01-01 00:00:00 UTC
UNKNOWN = {'state': 'unknown', 'checked_at': NOW, 'windows': []}
BAD_NUMBERS = (True, False, None, '0', -1, float('nan'), float('inf'), float('-inf'))
SHORT = {'seconds': 18000, 'remaining': 0.75, 'reset_at': NOW + 3600}
WEEK = {'seconds': 604800, 'remaining': 1, 'reset_at': NOW + 86400}


def rate_limit():
    return {'allowed': True, 'limit_reached': False, 'metadata': 'discard',
            'primary_window': {'limit_window_seconds': 18000, 'used_percent': 25,
                               'reset_at': NOW + 3600, 'metadata': 'discard'},
            'secondary_window': {'limit_window_seconds': 604800, 'used_percent': 0,
                                 'reset_at': NOW + 86400}}


def group():
    return {'name': 'Gemini Models', 'buckets': [
        {'id': 'gemini-weekly', 'window': 'weekly', 'remaining_fraction': 1,
         'reset_time': '2025-01-02T00:00:00Z', 'metadata': 'discard'},
        {'id': 'gemini-5h', 'window': '5h', 'remaining_fraction': 0.75,
         'reset_time': '2025-01-01T09:00:00.123456789+08:00'}]}


class Normalization(unittest.TestCase):
    def test_codex_projection_and_optional_windows(self):
        data = rate_limit()
        self.assertEqual(quota.codex(data, NOW),
                         {'state': 'ready', 'checked_at': NOW, 'windows': [SHORT, WEEK]})
        data['primary_window'] = None
        self.assertEqual(quota.codex(data, NOW)['windows'], [WEEK])
        del data['primary_window']
        self.assertEqual(quota.codex(data, NOW)['windows'], [WEEK])
        data['secondary_window'] = None
        self.assertEqual(quota.codex(data, NOW), UNKNOWN)

    def test_codex_exhaustion_signals(self):
        for flags in ({'allowed': False}, {'limit_reached': True}):
            self.assertEqual(quota.codex({**rate_limit(), **flags}, NOW),
                             {'state': 'exhausted', 'checked_at': NOW, 'windows': [SHORT, WEEK]})
        data = rate_limit()
        data['primary_window']['used_percent'] = 100
        self.assertEqual(quota.codex(data, NOW), {'state': 'exhausted', 'checked_at': NOW,
                                                  'windows': [dict(SHORT, remaining=0), WEEK]})
        del data['secondary_window']['reset_at']
        self.assertEqual(quota.codex(data, NOW), UNKNOWN)

    def test_codex_requires_complete_unambiguous_data(self):
        for data in (None, [], {}, {'allowed': False, 'limit_reached': True},
                     dict(rate_limit(), allowed=1), dict(rate_limit(), limit_reached=0),
                     dict(rate_limit(), primary_window={}), dict(rate_limit(), tertiary_window=SHORT)):
            self.assertEqual(quota.codex(data, NOW), UNKNOWN)
        for key in ('allowed', 'limit_reached'):
            data = rate_limit()
            del data[key]
            self.assertEqual(quota.codex(data, NOW), UNKNOWN)
        for key, values in [('used_percent', BAD_NUMBERS + (100.1,)),
                            ('limit_window_seconds', BAD_NUMBERS + (0, 1.5, 604800)),
                            ('reset_at', BAD_NUMBERS + (NOW - 1, NOW, float(NOW + 1)))]:
            for value in values:
                with self.subTest(key=key, value=value):
                    data = rate_limit()
                    data['primary_window'][key] = value
                    self.assertEqual(quota.codex(data, NOW), UNKNOWN)

    def test_gemini_group_order_offsets_and_zero(self):
        data = group()
        groups = [{'name': 'Other', 'buckets': []}, data]
        self.assertEqual(quota.gemini(groups, NOW),
                         {'state': 'ready', 'checked_at': NOW, 'windows': [WEEK, SHORT]})
        data['buckets'].reverse()
        data['buckets'][0].update(remaining_fraction=0, reset_time='2024-12-31T20:00:00-05:00')
        self.assertEqual(quota.gemini(groups, NOW), {'state': 'exhausted', 'checked_at': NOW,
                                                     'windows': [dict(SHORT, remaining=0), WEEK]})

    def test_gemini_requires_both_distinct_buckets_and_one_matching_group(self):
        week, short = group()['buckets']
        for groups in (None, {}, [], [None], [dict(group(), name='Other')], [group(), group()],
                       [{'name': 'Gemini Models'}]):
            self.assertEqual(quota.gemini(groups, NOW), UNKNOWN)
        for buckets in ([], [week], [short], [week, week], [week, short, {'id': 'extra'}],
                        [week, None], [week, dict(short, id='extra')], [week, dict(short, id=[])],
                        [week, dict(short, window='weekly')]):
            self.assertEqual(quota.gemini([dict(group(), buckets=buckets)], NOW), UNKNOWN)

    def test_gemini_rejects_invalid_fractions_and_times(self):
        bad_times = (None, NOW + 1, '2025-01-01T00:00:00Z', '2025-01-01T00:00:01+01:00',
                     '2025-01-02T00:00:00', '2025-01-02Z', '2025-02-30T12:00:00Z',
                     '2025-01-02T00:00:00+25:00')
        for key, values in [('remaining_fraction', BAD_NUMBERS + (1.01,)), ('reset_time', bad_times)]:
            for value in values:
                with self.subTest(key=key, value=value):
                    data = group()
                    data['buckets'][1][key] = value
                    self.assertEqual(quota.gemini([data], NOW), UNKNOWN)

    def test_invalid_host_time(self):
        for now in (True, 0, -1, float(NOW), None):
            expected = dict(UNKNOWN, checked_at=now)
            self.assertEqual(quota.codex(rate_limit(), now), expected)
            self.assertEqual(quota.gemini([group()], now), expected)


class Selection(unittest.TestCase):
    def setUp(self):
        self.snapshots = {'codex': quota.codex(rate_limit(), NOW),
                          'gemini': quota.gemini([group()], NOW)}

    def choose(self, work='implementation', **options):
        args = {'snapshots': self.snapshots, 'permitted': ['gemini', 'codex'], 'now': NOW}
        return quota.choose(work, **{**args, **options})

    def test_preferences_and_permissions(self):
        for work in ('implementation', 'review'):
            self.assertEqual(self.choose(work), 'codex')
            self.assertEqual(self.choose(work, permitted=['gemini']), 'gemini')
        for work in ('test', 'documentation'):
            self.assertEqual(self.choose(work), 'gemini')
            self.assertEqual(self.choose(work, permitted=['codex']), 'codex')

    def test_tightest_window_and_ten_percent_boundary(self):
        weekly = self.snapshots['codex']['windows'][1]
        short = self.snapshots['gemini']['windows'][1]
        weekly['remaining'] = 0.10001
        self.assertEqual(self.choose(), 'codex')
        weekly['remaining'] = 0.10
        self.assertEqual(self.choose(), 'gemini')
        short['remaining'] = 0.10
        self.assertEqual(self.choose(), 'codex')
        weekly['remaining'] = 0.01
        self.assertEqual(self.choose(), 'codex')
        weekly['remaining'] = 0.10001
        self.assertEqual(self.choose('test'), 'codex')
        weekly['remaining'] = 0
        self.assertEqual(self.choose(), 'gemini')

    def test_freshness_and_reset_boundaries(self):
        snapshot = self.snapshots['codex']
        snapshot['checked_at'] = NOW - 120
        self.assertEqual(self.choose(), 'codex')
        for checked in (NOW - 121, NOW + 1, float(NOW), True, None):
            snapshot['checked_at'] = checked
            self.assertEqual(self.choose(), 'gemini')
        snapshot['checked_at'] = NOW
        snapshot['windows'][1]['reset_at'] = NOW
        self.assertEqual(self.choose(), 'gemini')

    def test_invalid_ready_snapshot_cannot_be_selected(self):
        snapshot = self.snapshots['codex']
        bad_windows = [None, [], [SHORT, {}], [SHORT, SHORT], [dict(SHORT, seconds=True)],
                       [dict(SHORT, seconds=0)], [dict(SHORT, reset_at=float(NOW + 1))]]
        bad_windows.extend([SHORT, dict(WEEK, remaining=v)] for v in BAD_NUMBERS + (0, 1.1))
        for windows in bad_windows:
            with self.subTest(windows=windows):
                snapshot['windows'] = windows
                self.assertEqual(self.choose(), 'gemini')
                with self.assertRaises(ValueError):
                    self.choose(permitted=['codex'])

    def test_manual_selection_never_switches(self):
        self.snapshots['codex']['windows'][0]['remaining'] = 0.01
        self.assertEqual(self.choose('test', requested='codex'), 'codex')
        for requested in ('', 'other', [], 'gemini'):
            with self.assertRaises(ValueError):
                self.choose(permitted=['codex'], requested=requested)
        for state in ('exhausted', 'unknown', None):
            self.snapshots['codex']['state'] = state
            self.assertEqual(self.choose(), 'gemini')
            with self.assertRaises(ValueError):
                self.choose(requested='codex')
        self.snapshots['gemini'] = UNKNOWN
        with self.assertRaises(ValueError):
            self.choose()

    def test_invalid_selection_inputs(self):
        for permitted in (None, 'codex', [], ['codex', 'codex'], ['codex', 'other'], [[]]):
            with self.assertRaises(ValueError):
                self.choose(permitted=permitted)
        for work in (None, [], 'unsupported'):
            with self.assertRaises(ValueError):
                self.choose(work, requested='codex')
        for snapshots in (None, [], {}, {'codex': {}}, dict(self.snapshots, other=UNKNOWN)):
            with self.assertRaises(ValueError):
                self.choose(snapshots=snapshots)
        for now in (True, 0, float(NOW)):
            with self.assertRaises(ValueError):
                self.choose(now=now)


if __name__ == '__main__':
    unittest.main()
