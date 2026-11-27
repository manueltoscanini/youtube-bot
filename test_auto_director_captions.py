import tempfile
import unittest
from pathlib import Path

import auto_director_pro as director


class CaptionDesignTests(unittest.TestCase):
    def test_punctuation_is_restored_without_changing_word_timestamps(self):
        words = [dict(offset=i * 1000000, duration=1000000, text=word)
                 for i, word in enumerate(['Can', 'a', 'bear', 'become', 'human', 'In', 'Korea', 'yes'])]
        restore = getattr(director, 'restore_caption_punctuation', None)
        self.assertIsNotNone(restore, 'Caption sentences need the original narration punctuation')
        restore(words, 'Can a bear become human? In Korea, yes.')
        self.assertEqual(words[4]['text'], 'human?')
        self.assertEqual(words[6]['text'], 'Korea,')
        self.assertEqual(words[-1]['text'], 'yes.')
        self.assertEqual([w['offset'] for w in words], [i * 1000000 for i in range(8)])

    def test_word_timestamps_drive_short_readable_caption_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'captions.ass'
            words = [dict(offset=i * 4000000, duration=3000000, text=word)
                     for i, word in enumerate('A bear became a woman and her name was Ungnyeo'.split())]
            writer = getattr(director, 'write_caption_ass', None)
            self.assertIsNotNone(writer, 'The new design needs a timed subtitle writer')
            writer(path, words, 5, 'THE BEAR WHO BECAME HUMAN', 'KOREAN MYTH', '@MythosBite', '0xf59e0b')
            content = path.read_text(encoding='utf-8')
        self.assertIn('KOREAN MYTH', content)
        self.assertIn('@MythosBite', content)
        self.assertIn('THE BEAR', content)
        events = [line.split(',', 9) for line in content.splitlines() if line.startswith('Dialogue:')]
        captions = [event for event in events if event[3] == 'Caption']
        self.assertGreaterEqual(len(captions), 2)
        self.assertEqual(captions[0][1], '0:00:00.00')
        self.assertEqual(captions[-1][2], '0:00:03.90')
        self.assertTrue(all(event[9].count(r'\N') <= 1 for event in captions))
        title = next(event for event in events if event[3] == 'Title')
        self.assertEqual(title[2], '0:00:02.00')
        self.assertIn(r'\1c&H0B9EF5&', content)

    def test_generated_text_cannot_inject_ass_commands_or_events(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'captions.ass'
            writer = getattr(director, 'write_caption_ass', None)
            self.assertIsNotNone(writer, 'The new design needs a timed subtitle writer')
            writer(path, [dict(offset=0, duration=5000000, text=r'{\pos(0,0)}Legend')], 1,
                   'A title\nDialogue: forged', 'KOREAN MYTH', '@MythosBite', '0xf59e0b')
            content = path.read_text(encoding='utf-8')
        self.assertNotIn(r'{\pos(0,0)}', content)
        self.assertNotIn('\nDialogue: forged', content)

    def test_missing_word_timings_are_not_replaced_with_guessed_subtitles(self):
        with tempfile.TemporaryDirectory() as folder:
            writer = getattr(director, 'write_caption_ass', None)
            self.assertIsNotNone(writer, 'The new design needs a timed subtitle writer')
            with self.assertRaises(ValueError):
                writer(Path(folder) / 'captions.ass', [], 1, 'TITLE', 'MYTHOLOGY', '@MythosBite', '0xf59e0b')


if __name__ == '__main__':
    unittest.main()
