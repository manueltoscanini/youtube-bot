import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock

import autopilot.policy as policy
import autopilot_daily as pilot
from autopilot.state import LocalStore


NOW = datetime.fromisoformat('2026-11-18T09:00:00-03:00')


def scheduled_videos(count):
    return [{'id': str(i), 'status': {'privacyStatus': 'private', 'uploadStatus': 'processed',
            'publishAt': (NOW + timedelta(hours=4 + i * 8)).isoformat()}} for i in range(count)]


class QueueTests(unittest.TestCase):
    def test_third_slot_is_appended_without_moving_existing_videos(self):
        existing = ['2026-12-08T16:00:00Z', '2026-12-08T20:00:00Z']
        self.assertEqual(policy.next_publish_at(existing, NOW), '2026-12-08T23:00:00Z')

    def test_week_threshold_is_inclusive_and_empty_queue_is_low(self):
        for count, low in ((0, True), (41, True), (42, True), (43, False)):
            with self.subTest(count=count):
                result = policy.queue_summary(scheduled_videos(count), NOW)
                self.assertEqual(result['count'], count)
                self.assertEqual(result['low'], low)
                self.assertEqual(result['days'], round(count / 6, 1))

    def test_counts_only_unique_future_valid_scheduled_videos(self):
        videos = scheduled_videos(1)
        videos += [videos[0], {'id': 'draft', 'status': {'privacyStatus': 'private'}},
                   {'id': 'past', 'status': {'privacyStatus': 'private', 'publishAt': NOW.isoformat()}},
                   {'id': 'failed', 'status': {**videos[0]['status'], 'uploadStatus': 'rejected'}},
                   {'id': 'public', 'status': {**videos[0]['status'], 'privacyStatus': 'public'}},
                   {'id': 'processing-failed', 'status': videos[0]['status'],
                    'processingDetails': {'processingStatus': 'failed'}}]
        result = policy.queue_summary(videos, NOW)
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['last_publish_at'], videos[0]['status']['publishAt'])

    def test_failed_scan_is_unknown_not_an_empty_queue_and_other_channels_continue(self):
        clients = {c: Mock() for c in policy.CHANNELS}
        clients['cosmobite'].scan.side_effect = RuntimeError('scan failed')
        clients['mythosbite'].scan.return_value = scheduled_videos(42)
        clients['cryptobite'].scan.return_value = scheduled_videos(43)
        queues = pilot.collect_queues(clients, NOW)
        self.assertIsNone(queues['cosmobite'])
        self.assertTrue(queues['mythosbite']['low'])
        self.assertFalse(queues['cryptobite']['low'])
        for client in clients.values():
            client.scan.assert_called_once()

    def test_report_warns_at_one_week_and_is_sent_at_most_once_per_day(self):
        queues = {c: policy.queue_summary(scheduled_videos(43), NOW) for c in policy.CHANNELS}
        queues['mythosbite'] = policy.queue_summary(scheduled_videos(42), NOW)
        with tempfile.TemporaryDirectory() as temp, LocalStore(temp) as store:
            sender = Mock()
            pilot.report(store, '2026-11-18', sender, queues=queues)
            pilot.report(store, '2026-11-18', sender, queues=queues)
            sender.assert_called_once()
            message = sender.call_args.args[0]
            self.assertIn('/18', message)
            self.assertIn('ALERTA mythosbite', message)
            self.assertIn('42', message)
            self.assertNotIn('ALERTA cosmobite', message)
            self.assertNotIn('ALERTA cryptobite', message)

    def test_unknown_queue_never_generates_false_low_stock_alert(self):
        with tempfile.TemporaryDirectory() as temp, LocalStore(temp) as store:
            sender = Mock()
            pilot.report(store, '2026-11-18', sender, queues={'cosmobite': None})
            message = sender.call_args.args[0]
            self.assertNotIn('ALERTA cosmobite', message)
            self.assertIn('no verificada', message)


if __name__ == '__main__':
    unittest.main()
