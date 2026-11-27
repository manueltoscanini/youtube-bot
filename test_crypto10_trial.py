import importlib.util
import importlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class CryptoTrialTests(unittest.TestCase):
    def module(self):
        spec = importlib.util.spec_from_file_location('crypto10_trial', Path('azure/crypto10_trial.py'))
        module = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', {'autopilot_standard': importlib.import_module('autopilot_daily')}):
            spec.loader.exec_module(module)
        return module

    def test_ten_original_complete_storyboards_have_six_narrated_scenes(self):
        module = self.module()
        rows = json.loads(Path('azure/crypto10_storyboards.json').read_text())
        self.assertEqual(len(rows), 10)
        renderer = module.PreparedRenderer(Path('.'), Path('.'), None, rows)
        titles = []
        for _ in range(10):
            board = renderer.prepare({'id': 'a' * 32, 'channel': 'cryptobite'}, titles)
            titles.extend([board['topic'], board['title']])
            self.assertEqual(len(board['scenes']), 6)
            words = [len(s['spoken_text'].split()) for s in board['scenes']]
            self.assertTrue(135 <= sum(words) <= 145)
            self.assertTrue(6 <= words[0] <= 8)
            self.assertTrue(all(s['search_query'] for s in board['scenes']))
            self.assertIn('Source: https://', board['quote'])
        with self.assertRaises(ValueError):
            renderer.prepare({'id': 'a' * 32, 'channel': 'cryptobite'}, titles)

    def test_processing_is_polled_until_the_expected_private_schedule_is_confirmed(self):
        module = self.module()
        job = {'id': 'a' * 32, 'publish_at': '2099-12-03T14:00:00Z'}
        pending = {'id': 'video', 'snippet': {'description': '[autopilot:' + job['id'] + ']'},
                   'status': {'privacyStatus': 'private', 'publishAt': job['publish_at'], 'uploadStatus': 'uploaded'},
                   'processingDetails': {'processingStatus': 'processing'}}
        ready = {**pending, 'status': {**pending['status'], 'uploadStatus': 'processed'},
                 'processingDetails': {'processingStatus': 'succeeded'}}
        client, sleep = Mock(), Mock()
        client.get.side_effect = [pending] * 14 + [ready]
        self.assertTrue(module.wait_for_processing(client, 'video', job, sleep=sleep))
        self.assertEqual(sleep.call_count, 14)

    def test_failed_processing_stops_without_uploading_again(self):
        module = self.module()
        client = Mock()
        client.get.return_value = {'status': {'uploadStatus': 'rejected'}}
        self.assertFalse(module.wait_for_processing(client, 'video', {'id': 'a' * 32}))
        client.upload.assert_not_called()

    def test_limit_counts_previous_trial_intents_including_uncertain_uploads(self):
        module = self.module()
        jobs = {'old': {'channel': 'cryptobite', 'upload_day': '2026-11-21'},
                'new': {'channel': 'cryptobite', 'upload_day': '2026-11-21', 'status': 'uncertain'},
                'other': {'channel': 'mythosbite', 'upload_day': '2026-11-21'}}
        self.assertEqual(module.trial_limits(jobs, ['old', 'other'], '2026-11-21'), (11, 12))


if __name__ == '__main__':
    unittest.main()
