import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.find_spec('build_offer_card')
if SPEC:
    import build_offer_card as card
else:
    card = None


def example():
    return {
        'schema_version': 1, 'start': 0,
        'offer_duration': 6.4583333333, 'conditions_duration': 7.9583333333,
        'direction': 'СРЕДИЗЕМНОЕ МОРЕ', 'dates': '12 июня 2030',
        'ship': 'СУДНО ПРИМЕР',
        'price': {'amount': 'от €777', 'unit': 'с человека'},
        'conditions': {'title': 'УСЛОВИЯ ЦЕНЫ', 'lines': [
            'За человека во внутренней каюте', 'при двухместном размещении.',
            'Налоги, сборы и чаевые', 'включены.']},
    }


class OfferCardTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(card, 'Reusable offer-card builder is missing')

    def test_all_fields_are_substituted_without_msc_defaults(self):
        cfg = example()
        cfg.update(direction='НОРВЕЖСКИЕ ФЬОРДЫ', dates='5–12 июня 2027', ship='Costa Diadema')
        cfg['price'] = {'amount': 'от €975', 'unit': 'за человека'}
        cfg['conditions'] = {'title': 'ВКЛЮЧЕНО', 'lines': ['Каюта с окном', 'за двоих.', 'Портовые сборы', 'включены.']}
        output, receipt = card.build(cfg)
        for value in [cfg['direction'], cfg['dates'], cfg['ship'], *cfg['price'].values(), cfg['conditions']['title'], *cfg['conditions']['lines']]:
            self.assertIn(value, output)
        for old in ['MSC', '$590', '14 декабря', 'СРЕДИЗЕМНОЕ']:
            self.assertNotIn(old, output)
        self.assertEqual(receipt['fields'], {k: cfg[k] for k in ['direction', 'dates', 'ship', 'price', 'conditions']})
        self.assertEqual(receipt['generation']['paid_calls'], 0)

    def test_reference_timing_and_visual_entrances(self):
        output, receipt = card.build(example())
        self.assertIn('PlayResX: 1080', output)
        self.assertIn('PlayResY: 1920', output)
        self.assertIn(r'\move(80,174,80,150,0,360)', output)
        self.assertIn(r'\c&H0047D7FF&', output)
        events = [line.split(',', 9) for line in output.splitlines() if line.startswith('Dialogue:')]
        price = next(row for row in events if row[9].endswith('от €777'))
        self.assertEqual(price[1:3], ['0:00:03.25', '0:00:06.46'])
        terms = next(row for row in events if row[9].endswith('включены.'))
        self.assertEqual(terms[1:3], ['0:00:09.71', '0:00:14.42'])

    def test_card_can_start_later_on_full_timeline(self):
        cfg = example(); cfg['start'] = 10
        output, _ = card.build(cfg)
        self.assertIn('0:00:13.25,0:00:16.46', output)
        self.assertIn('0:00:19.71,0:00:24.42', output)

    def test_bad_timings_rejected(self):
        for key, value in [('start', -1), ('start', True), ('offer_duration', float('nan')), ('conditions_duration', float('inf')), ('offer_duration', 3), ('conditions_duration', 0)]:
            cfg = example(); cfg[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                card.build(cfg)

    def test_unsafe_missing_unknown_and_wrong_type_fields_rejected(self):
        bad = []
        for value in [r'{\pos(0,0)}Х', r'Море\NЦена', 'Море\nЦена', 'Море\x00Цена', '']:
            cfg = example(); cfg['direction'] = value; bad.append(cfg)
        for key in ['dates', 'price', 'conditions']:
            cfg = example(); del cfg[key]; bad.append(cfg)
        for change in [{'direction': 5}, {'schema_version': 2}, {'schema_version': True}, {'unexpected': 1}, {'price': {'amount': 'от €50', 'unit': 'за двоих', 'extra': 'x'}}]:
            cfg = example(); cfg.update(change); bad.append(cfg)
        cfg = example(); cfg['conditions']['lines'] = ['x'] * 5; bad.append(cfg)
        for cfg in bad:
            with self.subTest(cfg=cfg), self.assertRaises(ValueError): card.build(cfg)

    def test_long_text_fits_or_refuses_without_truncation(self):
        cfg = example(); cfg['direction'] = 'ВОСТОЧНОЕ СРЕДИЗЕМНОМОРЬЕ'
        output, _ = card.build(cfg)
        self.assertIn(cfg['direction'], output)
        cfg['direction'] = 'Сверхдлинноенаправление' * 20
        with self.assertRaisesRegex(ValueError, 'fit|long|width'):
            card.build(cfg)

    def test_short_conditions_supported(self):
        for count in range(1, 5):
            cfg = example(); cfg['conditions']['lines'] = cfg['conditions']['lines'][:count]
            output, _ = card.build(cfg)
            for line in cfg['conditions']['lines']: self.assertIn(line, output)

    def test_wide_characters_cannot_escape_card(self):
        cfg = example(); cfg['direction'] = 'W' * 26
        with self.assertRaisesRegex(ValueError, 'fit|long|width'):
            card.build(cfg)

    def test_explicit_caption_source_cannot_silently_drop_all_subtitles(self):
        source = '[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n[V4+ Styles]\nStyle: Caption,Arial,62\n[Events]\nDialogue: 1,0:00:00.00,0:00:01.00,Caption,,0,0,0,,Слова\n'
        with self.assertRaisesRegex(ValueError, 'CaptionMotion'):
            card.build(example(), captions_ass=source)

    def test_invalid_existing_caption_times_rejected(self):
        header = '[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n[V4+ Styles]\nStyle: CaptionMotion,Arial,62\n[Events]\n'
        for begin, end in [('0:00:02.00', '0:00:01.00'), ('0:00:01.00', '0:00:01.00'), ('bad', '0:00:01.00'), ('-1:00:00.00', '0:00:01.00')]:
            source = header + f'Dialogue: 3,{begin},{end},CaptionMotion,,0,0,0,,Слова\n'
            with self.subTest(begin=begin, end=end), self.assertRaises(ValueError):
                card.build(example(), captions_ass=source)

    def test_existing_captions_preserved_exactly_and_old_cards_removed(self):
        header = '[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n[V4+ Styles]\nStyle: CaptionMotion,Arial,62,&H00FFFFFF\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
        cue = r'Dialogue: 3,0:00:01.00,0:00:01.50,CaptionMotion,,0,0,0,,{\an2\pos(540,1580)}Точное {\c&H0047D7FF&}слово'
        source = header + 'Dialogue: 0,0:00:00.00,0:00:06.00,Offer,,0,0,0,,СТАРАЯ КАРТОЧКА\n' + cue + '\n'
        output, receipt = card.build(example(), captions_ass=source)
        self.assertIn(cue, output)
        self.assertNotIn('СТАРАЯ КАРТОЧКА', output)
        self.assertEqual(receipt['caption_events'], 1)
        with self.assertRaises(ValueError): card.build(example(), captions_ass=source.replace('PlayResX: 1080', 'PlayResX: 720'))

    def test_cli_keeps_inputs_intact_and_outputs_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); src = root/'offer.json'; dst=root/'card.ass'; receipt=root/'receipt.json'
            original=json.dumps(example(), ensure_ascii=False);src.write_text(original,encoding='utf-8')
            command=[sys.executable,'-B',str(Path(card.__file__)),str(src)]
            result=subprocess.run(command+[str(dst),'--receipt',str(receipt)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertTrue(dst.read_text(encoding='utf-8-sig').startswith('[Script Info]'))
            self.assertEqual(src.read_text(encoding='utf-8'),original)
            for output, args in [(src,[]),(dst,['--receipt',str(src)]),(dst,['--receipt',str(dst)])]:
                result=subprocess.run(command+[str(output)]+args,capture_output=True,text=True)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(src.read_text(encoding='utf-8'),original)


if __name__ == '__main__': unittest.main()
