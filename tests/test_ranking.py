import unittest
from types import SimpleNamespace

import ost_find as o
import search_quality as q


def found(source, title, url, summary=''):
    return o.Finding(source, title, url, summary, 'search')


class RankingTests(unittest.TestCase):
    def test_russian_word_forms_match(self):
        report = q.analyse('настройка сетевого рендера', [found('A', 'Настройки: сетевой рендер', 'https://a.example/x')])
        self.assertEqual(report['results'][0]['relevance'], 100)

    def test_person_surnames_stay_exact(self):
        report = q.analyse('Пётр Иванов', [found('A', 'Пётр Иванова', 'https://a.example/x')])
        self.assertEqual(report['results'][0]['relevance'], 50)

    def test_page_confirmed_by_two_sources_ranks_first(self):
        rows = [found('A', 'video player one', 'https://one.example/'), found('A', 'video player two', 'https://two.example/'),
                found('B', 'video player two', 'http://www.two.example/?utm_source=x')]
        report = q.analyse('video player', rows)
        self.assertEqual(len(report['results']), 2)
        self.assertEqual(report['results'][0]['domain'], 'two.example')

    def test_one_site_cannot_fill_the_top(self):
        rows = [found('A', f'video player {i}', f'https://same.example/{i}') for i in range(5)]
        rows.append(found('A', 'video player', 'https://other.example/'))
        domains = [r['domain'] for r in q.analyse('video player', rows)['results']]
        self.assertIn('other.example', domains[:4])

    def test_bot_check_page_is_hidden(self):
        report = q.analyse('blender', [found('A', 'Just a moment...', 'https://blender.example/')])
        self.assertTrue(report['results'][0]['filtered'])


class SourceHonestyTests(unittest.TestCase):
    def test_bot_check_is_an_error_not_an_empty_result(self):
        with self.assertRaises(o.SourceBlocked):
            o.require_results_page(SimpleNamespace(status_code=202, text='challenge'), 'result__a')

    def test_unrelated_engine_results_are_rejected(self):
        with self.assertRaises(o.SourceOffTopic):
            o.require_on_topic([found('Bing', 'Instagram login', 'https://instagram.com/')], 'сетевой рендер')


if __name__ == '__main__':
    unittest.main()
