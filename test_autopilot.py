import importlib
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
import io
import hashlib
import urllib.error
import time
import os
from datetime import datetime, timezone
from pathlib import Path


def load(name):
    try:
        return importlib.import_module(name)
    except ImportError as error:
        raise AssertionError(f'Missing autopilot component: {name}') from error


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = load('autopilot.policy')

    def test_titles_ignore_accents_punctuation_and_channel_hashtags(self):
        self.assertEqual(self.policy.normalize_title('ÓDIN: The Final Battle! #Shorts #MythosBite'),
                         self.policy.normalize_title('Odin the final battle'))
        self.assertTrue(self.policy.similar_title('Why Light Cannot Escape a Black Hole',
                                                  'Why light cannot escape the black hole #shorts'))
        self.assertFalse(self.policy.similar_title('The birth of a neutron star', 'The death of Baldr'))

    def test_schedule_extends_existing_queue_and_keeps_six_per_day(self):
        now = datetime.fromisoformat('2026-11-18T10:00:00-03:00')
        existing = ['2026-12-08T16:00:00Z', '2026-12-08T23:00:00Z']
        first = self.policy.next_publish_at(existing, now)
        self.assertEqual(first, '2026-12-09T12:00:00Z')
        added = [first]
        for _ in range(5):
            added.append(self.policy.next_publish_at(existing + added, now))
        self.assertEqual(added, [f'2026-12-09T{hour:02d}:00:00Z' for hour in (12, 14, 16, 18, 20, 23)])
        self.assertEqual(self.policy.next_publish_at(existing + added, now), '2026-12-10T12:00:00Z')

    def test_schedule_never_publishes_in_the_past_or_immediately(self):
        now = datetime.fromisoformat('2026-11-18T19:30:00-03:00')
        self.assertEqual(self.policy.next_publish_at([], now), '2026-11-19T12:00:00Z')

    def test_manual_slots_already_full_are_not_overfilled(self):
        now = datetime.fromisoformat('2026-11-18T10:00:00-03:00')
        existing = [f'2026-12-08T{hour:02d}:00:00Z' for hour in (9, 10, 11, 12, 13, 19)]
        self.assertEqual(self.policy.next_publish_at(existing, now), '2026-12-09T12:00:00Z')

    def test_uncertain_upload_attempts_count_toward_daily_limit(self):
        jobs = {'a': {'channel': 'cosmobite', 'upload_day': '2026-11-18', 'status': 'uncertain'},
                'b': {'channel': 'cosmobite', 'upload_day': '2026-11-18', 'status': 'uploaded'}}
        self.assertEqual(self.policy.daily_uploads(jobs, '2026-11-18', 'cosmobite'), 2)
        self.assertEqual(self.policy.daily_uploads(jobs, '2026-11-19'), 0)

    def test_cleanup_requires_confirmation_and_cannot_escape_job_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job = {'id': 'a' * 32, 'status': 'uncertain', 'confirmed': False}
            target = root / job['id']
            target.mkdir()
            (target / 'video.mp4').write_bytes(b'keep')
            with self.assertRaises(ValueError):
                self.policy.cleanup_job(root, job)
            self.assertTrue(target.exists())
            job.update(status='uploaded', confirmed=True)
            self.policy.cleanup_job(root, job)
            self.assertFalse(target.exists())
            job['id'] = '..'
            with self.assertRaises(ValueError):
                self.policy.cleanup_job(root, job)

    def test_cleanup_rejects_real_nested_link_and_preserves_outside_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'jobs'
            job = {'id': 'a' * 32, 'status': 'uploaded', 'confirmed': True}
            folder = root / job['id']
            folder.mkdir(parents=True)
            outside = Path(temp) / 'outside'
            outside.mkdir()
            sentinel = outside / 'keep.txt'
            sentinel.write_text('preserve')
            link = folder / 'link'
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(outside), str(link))
            else:
                link.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                self.policy.cleanup_job(root, job)
            self.assertEqual(sentinel.read_text(), 'preserve')


class LocalStateTests(unittest.TestCase):
    def test_state_survives_restarts_and_rejects_overlapping_runs(self):
        cls = load('autopilot.state').LocalStore
        with tempfile.TemporaryDirectory() as temp:
            with cls(temp) as first:
                first.state['jobs']['one'] = {'status': 'uncertain'}
                first.save()
                with self.assertRaises(RuntimeError):
                    with cls(temp):
                        pass
            with cls(temp) as restarted:
                self.assertEqual(restarted.state['jobs']['one']['status'], 'uncertain')

    def test_object_paths_cannot_escape_local_store(self):
        cls = load('autopilot.state').LocalStore
        with tempfile.TemporaryDirectory() as temp, cls(temp) as store:
            with self.assertRaises(ValueError):
                store.put_json('../credentials.json', {})
            store.put_json('credentials/cosmobite.json', {'refresh_token': 'fixture'})
            self.assertEqual(store.get_json('credentials/cosmobite.json')['refresh_token'], 'fixture')

    def test_blob_lease_loss_prevents_state_and_media_mutations(self):
        cls = load('autopilot.state').BlobStore
        client = Mock()
        blob = client.get_container_client.return_value.get_blob_client.return_value
        blob.download_blob.return_value.readall.return_value = json.dumps(load('autopilot.state').initial_state()).encode()
        with cls('https://fixture.blob.core.windows.net', client=client) as store:
            store.save()
            store.lost.set()
            before = blob.upload_blob.call_count
            with self.assertRaises(RuntimeError):
                store.save()
            with self.assertRaises(RuntimeError):
                store.put_json('credentials/test.json', {})
            self.assertEqual(blob.upload_blob.call_count, before)

    def test_corrupt_state_releases_local_lock(self):
        cls = load('autopilot.state').LocalStore
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'state.json'
            path.write_text('invalid')
            with self.assertRaises(json.JSONDecodeError):
                with cls(temp):
                    pass
            path.unlink()
            with cls(temp) as recovered:
                recovered.save()


class RemoteTests(unittest.TestCase):
    def test_free_request_crossing_midnight_counts_new_utc_day(self):
        module = load('autopilot.render')
        store = Mock(state={'requests': {}})
        clock = [datetime.fromisoformat('2026-11-18T23:59:59+00:00')]
        fake_datetime = Mock()
        fake_datetime.now.side_effect = lambda *a: clock[0]
        opener = Mock(return_value=io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}'))
        def sleep(_):
            clock[0] = datetime.fromisoformat('2026-11-19T00:00:01+00:00')
        router = module.FreeRouter(store, 'fixture', opener=opener, sleep=sleep)
        router.last = time.monotonic()
        with patch.object(module, 'datetime', fake_datetime):
            router.complete({'messages': []})
        self.assertEqual(store.state['requests'], {'2026-11-19': 1})

    def test_processing_uploads_are_not_confirmed_for_cleanup(self):
        module = load('autopilot.youtube')
        job = {'id': 'a' * 32, 'publish_at': '2099-12-09T16:00:00Z'}
        video = {'snippet': {'description': f"[autopilot:{job['id']}]"},
                 'status': {'privacyStatus': 'private', 'publishAt': job['publish_at'], 'uploadStatus': 'uploaded'}}
        for status in ('processing', 'failed'):
            video['processingDetails'] = {'processingStatus': status}
            self.assertFalse(module.confirmed(video, job))

    def test_truncated_playlist_scan_fails_closed(self):
        module = load('autopilot.youtube')
        service = Mock()
        service.channels.return_value.list.return_value.execute.return_value = {'items': [
            {'id': 'channel', 'snippet': {'customUrl': '@CosmoBite60'},
             'contentDetails': {'relatedPlaylists': {'uploads': 'p'}}}]}
        service.playlistItems.return_value.list.return_value.execute.return_value = {'pageInfo': {'totalResults': 12}}
        with self.assertRaises(RuntimeError):
            module.YouTube(service, Mock(state={'channel_ids': {}}), 'cosmobite').scan()

    def test_free_client_overrides_renderer_paid_model_and_caps_requests(self):
        cls = load('autopilot.render').FreeRouter
        store = Mock(state={'requests': {}})
        opener = Mock(return_value=io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}'))
        router = cls(store, 'fixture', opener=opener, sleep=lambda _: None)
        router.complete({'model': 'paid/model', 'messages': []})
        payload = json.loads(opener.call_args.args[0].data)
        self.assertEqual(payload['model'], 'baidu/ernie-5.5-flash-preview:free')
        self.assertNotIn('models', payload)
        day = datetime.now(timezone.utc).date().isoformat()
        store.state['requests'][day] = 40
        with self.assertRaises(RuntimeError):
            router.complete({'messages': []})
        self.assertEqual(opener.call_count, 1)
        with self.assertRaises(ValueError):
            cls(store, 'fixture', models=['paid/model'])

    def test_free_client_retries_three_times_and_counts_every_attempt(self):
        cls = load('autopilot.render').FreeRouter
        store = Mock(state={'requests': {}})
        opener = Mock(side_effect=urllib.error.HTTPError('https://fixture', 429, 'busy', {}, None))
        with self.assertRaises(RuntimeError):
            cls(store, 'fixture', opener=opener, sleep=lambda _: None).complete({'messages': []})
        self.assertEqual(opener.call_count, 3)
        self.assertEqual(sum(store.state['requests'].values()), 3)

    def test_auth_refresh_never_opens_browser_and_saves_rotated_credentials(self):
        module = load('autopilot.youtube')
        store = Mock()
        store.get_json.return_value = {'refresh_token': 'fixture'}
        creds = Mock(valid=False)
        creds.to_json.return_value = '{"refresh_token":"rotated"}'
        with patch('google.oauth2.credentials.Credentials.from_authorized_user_info', return_value=creds), \
             patch('googleapiclient.discovery.build'):
            module.connect(store, 'cosmobite')
        creds.refresh.assert_called_once()
        store.put_json.assert_called_once_with('credentials/cosmobite.json', {'refresh_token': 'rotated'})

    def test_scans_all_pages_and_private_scheduled_details(self):
        youtube = load('autopilot.youtube')
        service = Mock()
        service.channels.return_value.list.return_value.execute.return_value = {'items': [
            {'id': 'channel', 'snippet': {'customUrl': '@CosmoBite60'},
             'contentDetails': {'relatedPlaylists': {'uploads': 'playlist'}}}]}
        service.playlistItems.return_value.list.return_value.execute.side_effect = [
            {'items': [{'contentDetails': {'videoId': 'v1'}}], 'nextPageToken': 'next'},
            {'items': [{'contentDetails': {'videoId': 'v2'}}]}]
        service.videos.return_value.list.return_value.execute.return_value = {'items': [
            {'id': 'v2', 'snippet': {'title': 'Private'},
             'status': {'privacyStatus': 'private', 'publishAt': '2026-12-09T16:00:00Z'}},
            {'id': 'v1', 'snippet': {'title': 'Public'}, 'status': {'privacyStatus': 'public'}}]}
        store = Mock(state={'channel_ids': {}})
        client = youtube.YouTube(service, store, 'cosmobite')
        videos = client.scan()
        self.assertEqual([v['id'] for v in videos], ['v1', 'v2'])
        self.assertEqual(service.playlistItems.return_value.list.call_count, 2)
        self.assertEqual(videos[1]['status']['privacyStatus'], 'private')

    def test_wrong_channel_fails_before_upload_scan(self):
        youtube = load('autopilot.youtube')
        service = Mock()
        service.channels.return_value.list.return_value.execute.return_value = {'items': [
            {'id': 'wrong', 'snippet': {'customUrl': '@Wrong'}, 'contentDetails': {}}]}
        with self.assertRaises(RuntimeError):
            youtube.YouTube(service, Mock(state={'channel_ids': {}}), 'cosmobite').scan()
        service.playlistItems.assert_not_called()

    def test_complete_playlist_with_repeated_video_ids_reads_each_video_once(self):
        youtube = load('autopilot.youtube')
        service = Mock()
        service.channels.return_value.list.return_value.execute.return_value = {'items': [
            {'id': 'channel', 'snippet': {'customUrl': '@CosmoBite60'},
             'contentDetails': {'relatedPlaylists': {'uploads': 'playlist'}}}]}
        service.playlistItems.return_value.list.return_value.execute.side_effect = [
            {'pageInfo': {'totalResults': 3}, 'items': [
                {'contentDetails': {'videoId': 'v1'}}, {'contentDetails': {'videoId': 'v2'}}],
             'nextPageToken': 'next'},
            {'pageInfo': {'totalResults': 3}, 'items': [{'contentDetails': {'videoId': 'v1'}}]}]
        service.videos.return_value.list.return_value.execute.return_value = {'items': [
            {'id': 'v2', 'status': {'privacyStatus': 'private'}},
            {'id': 'v1', 'status': {'privacyStatus': 'public'}}]}
        videos = youtube.YouTube(service, Mock(state={'channel_ids': {}}), 'cosmobite').scan()
        self.assertEqual([v['id'] for v in videos], ['v1', 'v2'])
        self.assertEqual(service.videos.return_value.list.call_args.kwargs['id'], 'v1,v2')


class OrchestrationTests(unittest.TestCase):
    def test_duplicate_combined_topic_is_rejected_before_render(self):
        module = load('autopilot_daily')
        with tempfile.TemporaryDirectory() as temp, load('autopilot.state').LocalStore(Path(temp) / 'state') as store:
            client, renderer = Mock(), Mock()
            client.scan.return_value = [{'id': 'existing', 'snippet': {'title': 'An already published legend'}, 'status': {}}]
            renderer.prepare.return_value = {'topic': 'An already published legend', 'title': 'A different title'}
            module.run_daily(store, {'mythosbite': client}, renderer, Path(temp) / 'work')
            self.assertEqual(renderer.prepare.call_count, 3)
            renderer.render.assert_not_called()
            client.upload.assert_not_called()

    def test_reservations_do_not_double_count_remote_and_local_copy(self):
        module = load('autopilot_daily')
        date = '2099-12-09T16:00:00Z'
        remote = [{'id': 'v1', 'status': {'publishAt': date}}]
        jobs = {'a': {'id': 'a', 'video_id': 'v1', 'channel': 'cosmobite', 'confirmed': True, 'publish_at': date}}
        self.assertEqual(module.reserved_times(remote, jobs, 'cosmobite'), [date])

    def test_processing_poll_waits_without_reinserting(self):
        module = load('autopilot_daily')
        job = {'id': 'a' * 32, 'publish_at': '2099-12-09T16:00:00Z'}
        pending = {'snippet': {'description': f"[autopilot:{job['id']}]"},
                   'status': {'privacyStatus': 'private', 'publishAt': job['publish_at'], 'uploadStatus': 'uploaded'}}
        processed = {**pending, 'status': {**pending['status'], 'uploadStatus': 'processed'}}
        client = Mock()
        client.get.side_effect = [pending, processed]
        sleep = Mock()
        self.assertTrue(module.wait_confirmed(client, 'v1', job, sleep=sleep))
        sleep.assert_called_once_with(5)
        client.upload.assert_not_called()

    def test_duplicate_appearing_after_render_generates_another_topic(self):
        module = load('autopilot_daily')
        with tempfile.TemporaryDirectory() as temp, load('autopilot.state').LocalStore(Path(temp) / 'state') as store:
            renderer, client = Mock(), Mock()
            topics = iter(['fixture first topic', 'fixture replacement topic', 'fixture third topic',
                           'fixture fourth topic', 'fixture fifth topic', 'fixture sixth topic', 'fixture seventh topic'])
            def prepare(job, titles):
                topic = next(topics)
                return {'topic': topic, 'title': topic}
            renderer.prepare.side_effect = prepare
            video = Path(temp) / 'fixture.mp4'
            video.write_bytes(b'fixture')
            renderer.render.return_value = video
            existing = [{'id': 'manual', 'snippet': {'title': 'fixture first topic'}, 'status': {}}]
            scans = iter([[], [], existing])
            client.scan.side_effect = lambda: next(scans, existing)
            uploaded_titles = []
            def upload(path, job):
                uploaded_titles.append(job['storyboard']['title'])
                return job['id']
            client.upload.side_effect = upload
            client.get.side_effect = lambda vid: {'id': vid, 'snippet': {'description': f'[autopilot:{vid}]'},
                'status': {'privacyStatus': 'private', 'uploadStatus': 'processed',
                           'publishAt': store.state['jobs'][vid]['publish_at']}}
            with patch.object(module, 'similar_title', side_effect=lambda a, b: a == b):
                module.run_daily(store, {'cosmobite': client}, renderer, Path(temp) / 'work')
            self.assertEqual(uploaded_titles, ['fixture replacement topic', 'fixture third topic', 'fixture fourth topic',
                                              'fixture fifth topic', 'fixture sixth topic', 'fixture seventh topic'])
            self.assertEqual(renderer.prepare.call_count, 7)

    def test_confirmed_but_not_yet_listed_upload_still_reserves_its_slot(self):
        store, clients, _ = self.run_case()
        for channel in clients:
            dates = [j['publish_at'] for j in store.state['jobs'].values() if j['channel'] == channel]
            self.assertEqual(len(set(dates)), 6)

    def test_confirmed_artifact_cleanup_is_not_repeated_forever(self):
        module = load('autopilot_daily')
        with tempfile.TemporaryDirectory() as temp, load('autopilot.state').LocalStore(temp) as store:
            job = {'id': 'a' * 32, 'channel': 'cosmobite', 'status': 'uploaded', 'confirmed': True}
            store.state['jobs'][job['id']] = job
            client = Mock()
            client.scan.return_value = []
            with patch.object(store, 'delete', wraps=store.delete) as delete:
                module.reconcile(store, client, 'cosmobite', Path(temp) / 'work')
                module.reconcile(store, client, 'cosmobite', Path(temp) / 'work')
            self.assertEqual(delete.call_count, 1)

    def run_case(self, uncertain=False):
        module = load('autopilot_daily')
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = load('autopilot.state').LocalStore(Path(temp.name) / 'state')
        store.__enter__()
        self.addCleanup(store.__exit__, None, None, None)
        renderer = Mock()
        counter = iter(range(100))
        def prepare(job, titles):
            topic = f'Completely unique subject number {next(counter)}'
            return {'topic': topic, 'title': topic, 'quote': '', 'tags': []}
        renderer.prepare.side_effect = prepare
        video = Path(temp.name) / 'test.mp4'
        video.write_bytes(b'mock video')
        renderer.render.return_value = video
        clients = {c: Mock() for c in module.CHANNELS}
        for client in clients.values():
            client.scan.return_value = []
            client.upload.side_effect = TimeoutError('ambiguous') if uncertain else lambda path, job: job['id']
            client.get.side_effect = lambda vid: {'id': vid,
                'snippet': {'description': f'[autopilot:{vid}]'},
                'status': {'privacyStatus': 'private', 'uploadStatus': 'processed', 'publishAt': store.state['jobs'][vid]['publish_at']}}
        # Numeric mock titles would intentionally be fuzzy duplicates; distinguish fixtures exactly.
        with patch.object(module, 'similar_title', side_effect=lambda a, b: a == b):
            module.run_daily(store, clients, renderer, Path(temp.name) / 'work')
            first_count = sum(c.upload.call_count for c in clients.values())
            module.run_daily(store, clients, renderer, Path(temp.name) / 'work')
        return store, clients, first_count

    def test_repeat_run_never_exceeds_eighteen_or_six_per_channel(self):
        store, clients, first_count = self.run_case()
        self.assertEqual(first_count, 18)
        self.assertEqual(sum(c.upload.call_count for c in clients.values()), 18)
        self.assertTrue(all(c.upload.call_count == 6 for c in clients.values()))
        self.assertTrue(all(j['confirmed'] for j in store.state['jobs'].values()))

    def test_ambiguous_upload_is_preserved_and_never_reinserted(self):
        store, clients, first_count = self.run_case(uncertain=True)
        self.assertEqual(first_count, 3)
        self.assertEqual(sum(c.upload.call_count for c in clients.values()), 3)
        self.assertTrue(all(j['status'] == 'uncertain' for j in store.state['jobs'].values()))
        self.assertTrue(all((store.root / f"pending/{j['id']}.mp4").exists() for j in store.state['jobs'].values()))

    def test_reconcile_finds_marker_and_only_then_cleans(self):
        module = load('autopilot_daily')
        with tempfile.TemporaryDirectory() as temp, load('autopilot.state').LocalStore(temp) as store:
            job = {'id': 'a' * 32, 'channel': 'cosmobite', 'status': 'uncertain',
                   'publish_at': '2099-12-09T16:00:00Z', 'upload_day': '2026-11-18'}
            store.state['jobs'][job['id']] = job
            store.put_json('seed/cosmobite.json', [])
            client = Mock()
            client.scan.return_value = [{'id': 'recovered', 'snippet': {'description': f"[autopilot:{job['id']}]"},
                'status': {'privacyStatus': 'private', 'uploadStatus': 'processed', 'publishAt': job['publish_at']}}]
            module.reconcile(store, client, 'cosmobite', Path(temp) / 'work')
            self.assertEqual(job['video_id'], 'recovered')
            self.assertTrue(job['confirmed'])
            client.upload.assert_not_called()

    def test_report_is_deduplicated_even_when_delivery_times_out(self):
        module = load('autopilot_daily')
        with tempfile.TemporaryDirectory() as temp, load('autopilot.state').LocalStore(temp) as store:
            sender = Mock(side_effect=TimeoutError('ambiguous Telegram response'))
            module.report(store, '2026-11-18', sender)
            module.report(store, '2026-11-18', sender)
            self.assertEqual(sender.call_count, 1)

    def test_generation_failure_stops_after_three_attempts_and_skips_channel(self):
        module = load('autopilot_daily')
        with tempfile.TemporaryDirectory() as temp, load('autopilot.state').LocalStore(Path(temp) / 'state') as store:
            client, renderer = Mock(), Mock()
            client.scan.return_value = []
            renderer.prepare.side_effect = RuntimeError('voice/asset fixture failure')
            module.run_daily(store, {'cosmobite': client}, renderer, Path(temp) / 'work')
            module.run_daily(store, {'cosmobite': client}, renderer, Path(temp) / 'work')
            self.assertEqual(renderer.prepare.call_count, 3)
            client.upload.assert_not_called()
            self.assertEqual(next(iter(store.state['jobs'].values()))['status'], 'failed')

    def test_blacklist_ends_with_newest_remote_titles(self):
        module = load('autopilot_daily')
        store = Mock(state={'jobs': {}})
        store.get_json.return_value = ['video 0']
        remote = [{'snippet': {'title': f'video {i}'}} for i in range(150)]
        titles = module.known_titles(store, 'cosmobite', remote)
        self.assertEqual(titles[-100:][0], 'video 99')
        self.assertEqual(titles[-1], 'video 0')

    def test_cli_plan_is_offline_and_run_is_disabled_by_default(self):
        module = load('autopilot_daily')
        with patch.object(module, 'connect') as connect, patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(module.main(['plan']), 0)
            connect.assert_not_called()
        with patch.dict('os.environ', {'AUTOPILOT_ENABLED': 'false'}), patch('sys.stderr', new=io.StringIO()):
            with self.assertRaises(SystemExit):
                module.main(['run'])


class PackagingTests(unittest.TestCase):
    def test_cloud_gradient_respects_debian_ffmpeg_speed_range(self):
        prepare = load('azure.prepare_context')
        source = """import os
BASE_DIR = 'local'
OPENROUTER_KEY = ''
COVERR_KEY = ''
PIXABAY_KEY = ''
PEXELS_KEY = ''
def shade():
    return 'gradients=s=16x16:speed=0,format=rgba'
"""
        namespace = {'__file__': __file__}
        exec(compile(prepare.sanitize_director(source), '<cloud-renderer>', 'exec'), namespace)
        speed = float(namespace['shade']().split('speed=')[1].split(',')[0])
        self.assertGreaterEqual(speed, 0.00001)
        self.assertLessEqual(speed, 1)

    def test_auto_topic_hook_and_script_share_one_free_request(self):
        from test_auto_director_outro import auto_model_response
        module = load('autopilot.render')
        store = Mock(state={'requests': {}})
        opener = Mock(side_effect=lambda *args, **kwargs: io.BytesIO(auto_model_response('mythosbite')))
        router = module.FreeRouter(store, 'fixture', opener=opener, sleep=lambda _: None)
        with tempfile.TemporaryDirectory() as temp:
            renderer = module.Renderer(Path(__file__).parent, temp, router)
            board = renderer.prepare({'id': 'a' * 32, 'channel': 'mythosbite'}, ['FORBIDDEN TITLE'])
        self.assertEqual(board['topic'], 'An ancient hidden secret')
        self.assertEqual(sum(store.state['requests'].values()), 1)
        opener.assert_called_once()
        payload = json.loads(opener.call_args.args[0].data)
        self.assertEqual(payload['model'], 'baidu/ernie-5.5-flash-preview:free')
        messages = json.dumps(payload['messages'])
        self.assertIn('FORBIDDEN TITLE', messages)
        self.assertIn('HOOK FORMULAS', messages)

    def test_adapter_routes_original_storyboard_to_free_and_restores_engine(self):
        module = load('autopilot.render')
        engine = load('auto_director_pro')
        old_base, old_generate = engine.BASE_DIR, engine.generate_storyboard
        raw = {'id': '../../untrusted', 'title': 'A specific original topic #shorts', 'hook': 'An opening sentence.',
               'body': ' '.join(['A rich sentence with enough words for the original renderer to accept this narrated body.'] * 9),
               'cta': 'What would you do?', 'tags': 'invalid', 'quote': 'A quote.'}
        response = json.dumps({'choices': [{'message': {'content': json.dumps(raw)}}]}).encode()
        store = Mock(state={'requests': {}})
        opener = Mock(return_value=io.BytesIO(response))
        router = module.FreeRouter(store, 'fixture', opener=opener, sleep=lambda _: None)
        with tempfile.TemporaryDirectory() as temp:
            renderer = module.Renderer(Path(__file__).parent, temp, router)
            job = {'id': 'a' * 32, 'channel': 'cosmobite', 'topic': 'An original specific topic'}
            board = renderer.prepare(job, ['FORBIDDEN TITLE'])
        payload = json.loads(opener.call_args.args[0].data)
        self.assertEqual(payload['model'], 'baidu/ernie-5.5-flash-preview:free')
        self.assertIn('FORBIDDEN TITLE', payload['messages'][0]['content'])
        self.assertEqual(payload['reasoning'], {'effort': 'low'})
        self.assertEqual(board['id'], '01_' + job['id'])
        self.assertEqual(board['tags'], ['shorts', 'cosmobite'])
        self.assertEqual(engine.BASE_DIR, old_base)
        self.assertIs(engine.generate_storyboard, old_generate)

    def test_context_excludes_credentials_and_sanitizes_embedded_fallbacks(self):
        module = load('azure.prepare_context')
        source = Path(__file__).resolve().parent
        original = source / 'auto_director_pro.py'
        before = hashlib.sha256(original.read_bytes()).digest()
        with tempfile.TemporaryDirectory() as temp:
            out = module.prepare(source, Path(temp) / 'context')
            files = [p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()]
            self.assertEqual(len(files), 26)
            self.assertIn('autopilot/viral.py', files)
            self.assertIn('viral_intel/radar.py', files)
            self.assertIn('viral_intel/niches/cosmobite/sources.json', files)
            self.assertIn('hook-formulas-1.0.0/SKILL.md', files)
            self.assertFalse(any('.pickle' in p or '.env' in p or 'client_secret' in p for p in files))
            rendered = (out / 'autopilot_renderer.py').read_text(encoding='utf-8')
            self.assertNotIn('sk-or-v1-', rendered)
            self.assertNotIn('get_env("COVERR_API_KEY",', rendered)
            self.assertIn("os.environ.get('PEXELS_API_KEY', '')", rendered)
            self.assertNotIn('C:\\Users\\manue', rendered)
            with self.assertRaises(ValueError):
                module.prepare(source, out)
        self.assertEqual(hashlib.sha256(original.read_bytes()).digest(), before)

    def test_incomplete_video_details_fail_closed(self):
        youtube = load('autopilot.youtube')
        service = Mock()
        service.channels.return_value.list.return_value.execute.return_value = {'items': [
            {'id': 'channel', 'snippet': {'customUrl': '@CosmoBite60'},
             'contentDetails': {'relatedPlaylists': {'uploads': 'p'}}}]}
        service.playlistItems.return_value.list.return_value.execute.return_value = {
            'items': [{'contentDetails': {'videoId': 'missing'}}]}
        service.videos.return_value.list.return_value.execute.return_value = {'items': []}
        with self.assertRaises(RuntimeError):
            youtube.YouTube(service, Mock(state={'channel_ids': {}}), 'cosmobite').scan()

    def test_run_daily_prioritizes_shortest_scheduled_queue(self):
        module = load('autopilot_daily')
        future = lambda i: {'id': f'v{i}', 'snippet': {'title': f'Existing {i}'},
                            'status': {'privacyStatus': 'private', 'uploadStatus': 'processed',
                                       'publishAt': f'2099-12-{10 + i:02d}T16:00:00Z'}}
        with tempfile.TemporaryDirectory() as temp:
            with load('autopilot.state').LocalStore(Path(temp) / 'state') as store:
                order = []
                def make_client(name, count):
                    client = Mock()
                    client.scan.return_value = [future(i) for i in range(count)]
                    client.upload.side_effect = lambda path, job: (order.append(name), job['id'])[1]
                    client.get.side_effect = lambda vid: {
                        'id': vid, 'snippet': {'description': f'[autopilot:{vid}]'},
                        'status': {'privacyStatus': 'private', 'uploadStatus': 'processed',
                                   'publishAt': store.state['jobs'][vid]['publish_at']}}
                    return client
                clients = {'cosmobite': make_client('cosmobite', 5),
                           'mythosbite': make_client('mythosbite', 8),
                           'cryptobite': make_client('cryptobite', 2)}
                video = Path(temp) / 'clip.mp4'
                video.write_bytes(b'mock video')
                counter = iter(range(1, 50))
                renderer = Mock()
                renderer.prepare.side_effect = lambda job, titles: {
                    'id': '01_' + job['id'], 'topic': f'topic-{next(counter)}', 'title': f'Title {next(counter)}',
                    'tags': ['shorts'], 'quote': 'q', 'scenes': [{'spoken_text': 'hi'}] * 6}
                renderer.render.return_value = video
                with patch.object(module, 'similar_title', side_effect=lambda a, b: a == b):
                    module.run_daily(store, clients, renderer, Path(temp) / 'work')
        self.assertEqual(order[:6], ['cryptobite'] * 6)
        self.assertEqual(order[6:12], ['cosmobite'] * 6)
        self.assertEqual(order[12:18], ['mythosbite'] * 6)

    def test_free_router_rotates_to_fallback_on_empty_content(self):
        cls = load('autopilot.render').FreeRouter
        store = Mock(state={'requests': {}})
        opener = Mock(side_effect=[
            io.BytesIO(b'{"choices":[{"message":{"content":""}}]}'),
            io.BytesIO(b'{"choices":[{"message":{"content":"{\\"hook\\":\\"ok\\"}"}}]}'),
        ])
        router = cls(store, 'fixture', models=['baidu/ernie-5.5-flash-preview:free', 'openrouter/free'],
                     opener=opener, sleep=lambda _: None)
        result = json.loads(router.complete({'messages': []}))
        self.assertEqual(result['choices'][0]['message']['content'], '{"hook":"ok"}')
        models_tried = [json.loads(c.args[0].data)['model'] for c in opener.call_args_list]
        self.assertEqual(models_tried, ['baidu/ernie-5.5-flash-preview:free', 'openrouter/free'])


if __name__ == '__main__':
    unittest.main()
