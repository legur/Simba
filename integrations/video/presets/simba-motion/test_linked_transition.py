import unittest

import build_offer_card as card
from test_build_offer_card import example


def linked_config():
    cfg = example()
    cfg['transition'] = 'linked'
    return cfg


def events(output):
    return [line.split(',', 9) for line in output.splitlines() if line.startswith('Dialogue:')]


class LinkedTransitionTests(unittest.TestCase):
    def test_reference_linked_geometry_and_timing(self):
        output, receipt = card.build(linked_config())
        rows = events(output)
        expanding = next(row for row in rows if r'\move(80,150,-24,-24,0,375)' in row[9])
        self.assertEqual(expanding[1:3], ['0:00:06.08', '0:00:06.46'])
        shrinking = next(row for row in rows if r'\move(-24,-24,80,150,0,375)' in row[9])
        self.assertEqual(shrinking[1:3], ['0:00:06.88', '0:00:07.25'])
        self.assertIn(r'\move(136,190,136,480,0,417)', output)
        title = next(row for row in rows if row[9].endswith('УСЛОВИЯ ЦЕНЫ'))
        self.assertEqual(title[1:3], ['0:00:07.30', '0:00:14.42'])
        unit = next(row for row in rows if row[9].endswith('с человека'))
        self.assertEqual(unit[2], '0:00:06.17')
        self.assertEqual(receipt['transition']['mode'], 'linked')
        self.assertAlmostEqual(receipt['transition']['video_crossfade_seconds'], 5 / 12)
        self.assertEqual(receipt['generation']['paid_calls'], 0)

    def test_later_start_and_different_scene_duration(self):
        cfg = linked_config(); cfg.update(start=10, offer_duration=7, conditions_duration=5)
        output, receipt = card.build(cfg)
        self.assertIn('0:00:16.62,0:00:17.00', output)
        title = next(row for row in events(output) if row[9].endswith('УСЛОВИЯ ЦЕНЫ'))
        self.assertEqual(title[1:3], ['0:00:17.84', '0:00:22.00'])
        self.assertAlmostEqual(receipt['transition']['start'], 17 - 10/24)
        self.assertAlmostEqual(receipt['transition']['settled'], 17 + 19/24)

    def test_standard_remains_default_and_can_be_explicit(self):
        cfg = example(); default, _ = card.build(cfg)
        cfg['transition'] = 'standard'; explicit, receipt = card.build(cfg)
        self.assertEqual(default, explicit)
        self.assertNotIn(r'\move(80,150,-24,-24,0,375)', explicit)
        self.assertEqual(receipt['transition']['mode'], 'standard')

    def test_short_offer_rejected_for_linked_only(self):
        cfg = linked_config(); cfg['offer_duration'] = 4.2
        with self.assertRaises(ValueError): card.build(cfg)
        cfg['transition'] = 'standard'; card.build(cfg)
        cfg['transition'] = 'linked'; cfg['offer_duration'] = 4.8
        output, _ = card.build(cfg)
        for row in events(output):
            self.assertGreater(card._caption_time(row[2]), card._caption_time(row[1]))

    def test_invalid_modes_rejected(self):
        for mode in ['', 'wipe', None, True, {}, []]:
            cfg = linked_config(); cfg['transition'] = mode
            with self.subTest(mode=mode), self.assertRaises(ValueError): card.build(cfg)

    def test_new_fields_and_short_conditions_keep_transition(self):
        cfg = linked_config(); cfg.update(direction='ФЬОРДЫ', dates='июнь 2030', ship='Судно Пример')
        cfg['price'] = {'amount': 'от €888', 'unit': 'за двоих'}
        for count in range(1, 5):
            cfg['conditions']['lines'] = ['Готовое условие'] * count
            output, receipt = card.build(cfg)
            for value in ['ФЬОРДЫ', 'июнь 2030', 'Судно Пример', 'от €888', 'за двоих', 'Готовое условие']:
                self.assertIn(value, output)
            self.assertEqual(receipt['fields']['conditions']['lines'], cfg['conditions']['lines'])

    def test_linked_preserves_caption_text_and_time(self):
        cue = r'Dialogue: 3,0:00:06.50,0:00:06.75,CaptionMotion,,0,0,0,,{\an2\pos(540,1580)}Точная фраза'
        source = '[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n[V4+ Styles]\nStyle: CaptionMotion,Arial,62\n[Events]\n' + cue + '\n'
        output, receipt = card.build(linked_config(), captions_ass=source)
        self.assertIn(cue, output)
        self.assertEqual(receipt['caption_events'], 1)


if __name__ == '__main__': unittest.main()
