from array import array
import json
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import auto_director_pro as director


ROOT = Path(__file__).resolve().parent
CHANNELS = ('mythosbite', 'cryptobite', 'cosmobite')
BODY = ' '.join([
    'The ancient world concealed a powerful secret beneath the mountains where generations of brave travelers searched for answers among the silent stones and forgotten ruins.',
    'Their journey revealed a mystery that challenged everything they believed about courage and destiny as shadows gathered across the valley beneath the cold evening sky.',
    'A single discovery brought the hidden truth into the light and forced each traveler to confront the consequences of choices made long before their arrival.',
    'By sunrise the danger had passed but the memory of that extraordinary night would remain alive in every story their children carried into the future.',
])


def model_response(channel):
    raw = dict(id='01_outro_test', title='The hidden truth #shorts', card_title='HIDDEN TRUTH',
               quote='The truth outlives the darkness.',
               hook='What was hidden beneath the mountain?', body=BODY,
               cta=f'Who will discover the next secret? Subscribe to {director.CHANNEL_CONFIG[channel]["handle"]}.')
    return json.dumps({'choices': [{'message': {'content': json.dumps(raw)}}]}).encode()


def auto_model_response(channel):
    response = json.loads(model_response(channel))
    raw = json.loads(response['choices'][0]['message']['content'])
    raw.update(topic='An ancient hidden secret', hook='This ancient secret changed the world forever.',
               body=BODY + ' Its discovery challenged every witness to reconsider the past and question the legends they had inherited from their ancestors.',
               cta='Could you face the same choice if that forgotten secret suddenly became your responsibility?')
    response['choices'][0]['message']['content'] = json.dumps(raw)
    return json.dumps(response).encode()


def probe(path):
    return json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path),
    ]))


class StoryboardSubscriptionTests(unittest.TestCase):
    def test_auto_topic_and_hooks_are_requested_with_storyboard_once(self):
        for channel in CHANNELS:
            with self.subTest(channel=channel), patch.object(director.urllib.request, 'urlopen') as request:
                request.return_value.__enter__.return_value.read.return_value = auto_model_response(channel)
                board = director.generate_storyboard(channel, None, '01')
                request.assert_called_once()
                prompt = json.loads(request.call_args.args[0].data)['messages'][0]['content']
                self.assertIn('HOOK FORMULAS', prompt)
                self.assertIn('6-8 words', prompt)
                self.assertIn('Never invent statistics', prompt)
                self.assertIn('Choose ONE specific', prompt)
                self.assertEqual(board['topic'], 'An ancient hidden secret')
                self.assertEqual(len(board['scenes']), 6)
                words = sum(len(scene['spoken_text'].split()) for scene in board['scenes'])
                self.assertTrue(135 <= words <= 145)

    def test_auto_topic_rejects_short_script_without_separate_expansion(self):
        short = json.loads(model_response('cryptobite'))
        raw = json.loads(short['choices'][0]['message']['content'])
        raw['topic'] = 'An original crypto topic'
        short['choices'][0]['message']['content'] = json.dumps(raw)
        with patch.object(director.urllib.request, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.side_effect = [
                json.dumps(short).encode(), auto_model_response('cryptobite'),
            ]
            director.generate_storyboard('cryptobite', None, '01')
        self.assertEqual(request.call_count, 2)
        for call in request.call_args_list:
            self.assertEqual(json.loads(call.args[0].data)['response_format'], {'type': 'json_object'})

    def test_auto_topic_rejects_missing_topic(self):
        response = json.loads(auto_model_response('cryptobite'))
        raw = json.loads(response['choices'][0]['message']['content'])
        raw.pop('topic')
        response['choices'][0]['message']['content'] = json.dumps(raw)
        with patch.object(director.urllib.request, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
            with self.assertRaisesRegex(ValueError, 'topic'):
                director.generate_storyboard('cryptobite', None, '01')
        self.assertEqual(request.call_count, 3)

    def test_invalid_storyboard_is_retried_on_free_model(self):
        incomplete = json.loads(model_response('cryptobite'))
        raw = json.loads(incomplete['choices'][0]['message']['content'])
        raw['cta'] = None
        incomplete['choices'][0]['message']['content'] = json.dumps(raw)
        for invalid in (
            {'choices': [{'finish_reason': 'length', 'message': {'content': None}}]},
            incomplete,
            {'choices': [{'message': {'content': '{broken json'}}]},
        ):
            with self.subTest(invalid=invalid), patch.object(director.urllib.request, 'urlopen') as request:
                request.return_value.__enter__.return_value.read.side_effect = [
                    json.dumps(invalid).encode(), model_response('cryptobite'),
                ]
                board = director.generate_storyboard('cryptobite', 'A hidden truth', '58')
                self.assertEqual(request.call_count, 2)
                self.assertTrue(all(scene['spoken_text'] for scene in board['scenes']))
                for call in request.call_args_list:
                    self.assertEqual(json.loads(call.args[0].data)['model'], 'baidu/ernie-5.5-flash-preview:free')

    def test_null_optional_fields_use_defaults(self):
        response = json.loads(model_response('cryptobite'))
        raw = json.loads(response['choices'][0]['message']['content'])
        raw.update(dict.fromkeys(('id', 'title', 'card_title', 'topic_label', 'quote', 'tags', 'queries', 'sources')))
        response['choices'][0]['message']['content'] = json.dumps(raw)
        with patch.object(director.urllib.request, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
            board = director.generate_storyboard('cryptobite', 'A hidden truth', '58')
        self.assertEqual(board['id'], '58_a_hidden_truth')
        self.assertEqual(board['title'], 'A hidden truth #shorts')
        self.assertTrue(board['tags'])
        self.assertTrue(all(scene['search_query'] and scene['source_type'] for scene in board['scenes']))

    def test_empty_responses_stop_after_three_free_attempts(self):
        response = {'choices': [{'message': {'content': None}}]}
        with patch.object(director.urllib.request, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
            with self.assertRaisesRegex(ValueError, '3 intentos gratuitos'):
                director.generate_storyboard('cryptobite', 'A hidden truth', '58')
        self.assertEqual(request.call_count, 3)

    def test_storyboard_and_retries_use_only_free_models(self):
        for channel in CHANNELS:
            for expand in (False, True):
                with self.subTest(channel=channel, expand=expand):
                    response = json.loads(model_response(channel))
                    if expand:
                        raw = json.loads(response['choices'][0]['message']['content'])
                        raw['body'] = 'A hidden secret changed the world.'
                        response['choices'][0]['message']['content'] = json.dumps(raw)
                    with patch.object(director.urllib.request, 'urlopen') as request:
                        request.return_value.__enter__.return_value.read.side_effect = [
                            json.dumps(response).encode(), model_response(channel),
                        ]
                        director.generate_storyboard(channel, 'A hidden truth', '01')
                    self.assertEqual(request.call_count, 2 if expand else 1)
                    for call in request.call_args_list:
                        payload = json.loads(call.args[0].data)
                        self.assertEqual(payload['model'], 'baidu/ernie-5.5-flash-preview:free')
                        self.assertNotIn('models', payload)
                        self.assertEqual(payload['reasoning'], {'effort': 'low'})
                        self.assertGreaterEqual(payload['max_tokens'], 2000)
                        self.assertEqual(payload['response_format'], {'type': 'json_object'})

    def test_cultural_origin_is_preserved_separately_from_title(self):
        response = json.loads(model_response('mythosbite'))
        raw = json.loads(response['choices'][0]['message']['content'])
        raw.update(topic_label='KOREAN MYTH', card_title='THE BEAR WHO BECAME HUMAN')
        response['choices'][0]['message']['content'] = json.dumps(raw)
        with patch.object(director.urllib.request, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
            storyboard = director.generate_storyboard('mythosbite', 'Ungnyeo', '01')
        self.assertEqual(storyboard.get('topic_label'), 'KOREAN MYTH')
        self.assertEqual(storyboard['card_title'], 'THE BEAR WHO BECAME HUMAN')

    def test_promotions_are_removed_from_all_generated_fields(self):
        raw = dict(id='01_test', hook='What happened? Subscribe for more.',
                   body=BODY + ' Remember to subscribe to our channel.',
                   cta='What would you do?', quote='The truth endures. Subscribe now.')
        response = json.dumps({'choices': [{'message': {'content': json.dumps(raw)}}]}).encode()
        with patch.object(director.urllib.request, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = response
            storyboard = director.generate_storyboard('mythosbite', 'A hidden truth', '01')
        self.assertNotIn('subscribe', json.dumps(storyboard).lower())
        self.assertEqual(storyboard['scenes'][0]['spoken_text'], 'What happened?')
        self.assertEqual(storyboard['quote'], 'The truth endures.')

    def test_subscription_is_removed_and_story_closing_is_kept(self):
        for channel in CHANNELS:
            with self.subTest(channel=channel), patch.object(director.urllib.request, 'urlopen') as request:
                request.return_value.__enter__.return_value.read.return_value = model_response(channel)
                storyboard = director.generate_storyboard(channel, 'A hidden truth', '01')
                spoken = ' '.join(s['spoken_text'] for s in storyboard['scenes'])
                self.assertNotIn('subscribe', spoken.lower())
                self.assertIn('Who will discover the next secret?', spoken)
                self.assertEqual(len(storyboard['scenes']), 6)

    def test_promotional_follow_is_removed_but_story_actions_are_kept(self):
        raw = dict(id='01_test', hook='The travelers follow the river.', body=BODY,
                   cta='Follow @CosmoBite60 for more discoveries.')
        response = json.dumps({'choices': [{'message': {'content': json.dumps(raw)}}]}).encode()
        with patch.object(director.urllib.request, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = response
            storyboard = director.generate_storyboard('cosmobite', 'A hidden truth', '01')
        spoken = ' '.join(s['spoken_text'] for s in storyboard['scenes'])
        self.assertNotIn('Follow @CosmoBite60', spoken)
        self.assertIn('travelers follow the river', spoken)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class OutroRenderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        output_root = ROOT / 'output'
        self.temp = tempfile.TemporaryDirectory(prefix='outro_integration_', dir=output_root)
        self.root = Path(self.temp.name).resolve()
        self.assertTrue(self.root.is_relative_to(output_root.resolve()))
        self.addCleanup(self.temp.cleanup)
        self.photo = self.root / 'scene.png'
        self.narration = self.root / 'narration.mp3'
        for args in [
            ['-f', 'lavfi', '-i', 'color=c=navy:s=128x224', '-frames:v', '1', str(self.photo)],
            ['-f', 'lavfi', '-i', 'sine=frequency=220:sample_rate=24000:duration=1', '-c:a', 'libmp3lame', '-b:a', '192k', str(self.narration)],
        ]:
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *args], check=True)

    async def test_correct_channel_outro_is_present_before_upload(self):
        narration_duration = float(probe(self.narration)['format']['duration'])
        for channel in CHANNELS:
            with self.subTest(channel=channel):
                brand = self.root / 'channels' / channel / 'branding'
                brand.mkdir(parents=True)
                source_outro = ROOT / 'channels' / channel / 'branding' / 'outro_subscribe_4s.mp4'
                shutil.copyfile(source_outro, brand / source_outro.name)
                voice = AsyncMock()
                voice.save.side_effect = lambda path: shutil.copyfile(self.narration, path)

                async def audio_stream():
                    yield {'type': 'audio', 'data': self.narration.read_bytes()}
                    words = tts.call_args.args[0].split()
                    step = int(narration_duration * 10000000 / len(words))
                    for i, word in enumerate(words):
                        yield {'type': 'WordBoundary', 'offset': i * step, 'duration': step, 'text': word}

                voice.stream = Mock(side_effect=audio_stream)
                asset = AsyncMock(return_value=('photo', str(self.photo), 'local test'))
                with patch.object(director, 'BASE_DIR', str(self.root)), \
                     patch.object(director.urllib.request, 'urlopen') as request, \
                     patch.object(director.edge_tts, 'Communicate', return_value=voice) as tts, \
                     patch.object(director, 'fetch_scene_asset_cascada', asset), \
                     patch.object(director, 'upload_short_to_youtube') as upload, \
                     patch('builtins.print') as log:
                    request.return_value.__enter__.return_value.read.return_value = model_response(channel)
                    try:
                        output = await director.produce_short_pro(channel, 'A hidden truth', do_upload=True)
                    except RuntimeError:
                        self.fail(str(log.call_args_list[-2:]))
                data = probe(output)
                self.assertAlmostEqual(float(data['format']['duration']), narration_duration + 4, delta=0.12)
                self.assertNotIn('subscribe', tts.call_args.args[0].lower())
                if channel == 'cryptobite':
                    self.assertEqual(tts.call_args.args[1], 'en-US-AndrewMultilingualNeural')
                if channel == 'mythosbite':
                    self.assertEqual(tts.call_args.args[1], 'en-US-EmmaMultilingualNeural')
                if channel == 'cosmobite':
                    self.assertEqual(tts.call_args.args[1], 'en-US-BrianMultilingualNeural')
                    self.assertEqual(tts.call_args.kwargs['rate'], '+0%')
                    self.assertEqual(tts.call_args.kwargs['pitch'], '+0Hz')
                upload.assert_called_once()
                self.assertEqual(upload.call_args.args[1], output)
                self.assertNotIn('subscribe', upload.call_args.args[2]['narration'].lower())
                captions = self.root / 'channels' / channel / 'temp_texts' / '01_outro_test_captions.ass'
                self.assertTrue(captions.is_file(), 'The main narration needs synchronized subtitles')
                self.assertNotIn('The truth outlives the darkness.', captions.read_text(encoding='utf-8'))

                def frame(path, seconds):
                    return subprocess.check_output([
                        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(path), '-ss', str(seconds),
                        '-vf', 'scale=64:114', '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-',
                    ])

                expected = frame(source_outro, 2)
                actual = frame(output, narration_duration + 2)
                self.assertEqual(len(actual), len(expected))
                self.assertLess(sum(abs(a - b) for a, b in zip(actual, expected)) / len(actual), 4)
                self.assertAlmostEqual(float(next(s for s in data['streams'] if s['codec_type'] == 'audio')['duration']),
                                       narration_duration + 4, delta=0.12)

                def audio_samples(path, seconds):
                    return array('f', subprocess.check_output([
                        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-ss', str(seconds), '-i', str(path),
                        '-t', '2.5', '-vn', '-ar', '8000', '-ac', '1', '-f', 'f32le', '-',
                    ]))

                expected_audio = audio_samples(source_outro, 0.5)
                actual_audio = audio_samples(output, narration_duration + 0.5)
                energy = math.sqrt(sum(a * a for a in actual_audio) * sum(b * b for b in expected_audio))
                self.assertGreater(energy, 0)
                correlation = sum(a * b for a, b in zip(actual_audio, expected_audio)) / energy
                self.assertGreater(correlation, 0.9, 'The outro voice differs from the approved channel clip')

    async def test_missing_outro_stops_before_story_generation(self):
        with patch.object(director, 'BASE_DIR', str(self.root)), \
             patch.object(director, 'generate_storyboard', side_effect=AssertionError('Generation must not start')) as generate, \
             patch('builtins.print'):
            with self.assertRaises(FileNotFoundError):
                await director.produce_short_pro('mythosbite', 'A hidden truth')
            generate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
