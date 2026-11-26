import unittest
from datetime import datetime
from unittest.mock import patch, Mock

import requests


def http_failure(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError('private-token-value upstream body', response=response)


class TushareTransportTests(unittest.TestCase):
    def query(self):
        from src.research.tushare_data import TushareResearchClient
        return TushareResearchClient(token='private-token-value').query('trade_cal', {}, '')

    @patch('src.research.tushare_data.time.sleep')
    def test_transient_gateway_recovers_with_real_response(self, sleep):
        response = Mock()
        response.json.return_value = {'code': 0, 'data': {'fields': ['is_open'], 'items': [[1]]}}
        with patch('src.research.tushare_data.requests.post', side_effect=[http_failure(502), response]) as post:
            self.assertEqual(self.query(), [{'is_open': 1}])
        self.assertEqual(post.call_count, 2)

    @patch('src.research.tushare_data.time.sleep')
    def test_gateway_exhaustion_has_safe_status_and_attempt_count(self, sleep):
        with patch('src.research.tushare_data.requests.post', side_effect=http_failure(502)) as post:
            with self.assertRaises(RuntimeError) as caught:
                self.query()
        self.assertEqual(post.call_count, 3)
        self.assertIn('HTTP 502', str(caught.exception))
        self.assertIn('attempts=3', str(caught.exception))
        self.assertNotIn('private-token-value', str(caught.exception))

    def test_client_http_error_is_not_retried(self):
        with patch('src.research.tushare_data.requests.post', side_effect=http_failure(401)) as post:
            with self.assertRaisesRegex(RuntimeError, 'HTTP 401'):
                self.query()
        self.assertEqual(post.call_count, 1)

    @patch('src.research.tushare_data.time.sleep')
    def test_timeout_exhaustion_is_not_empty_data(self, sleep):
        with patch('src.research.tushare_data.requests.post', side_effect=requests.ReadTimeout('private-token-value')) as post:
            with self.assertRaisesRegex(RuntimeError, 'ReadTimeout.*attempts=3') as caught:
                self.query()
        self.assertEqual(post.call_count, 3)
        self.assertNotIn('private-token-value', str(caught.exception))

    def test_permission_code_is_not_retried(self):
        response = Mock()
        response.json.return_value = {'code': 2002, 'msg': 'private-token-value'}
        with patch('src.research.tushare_data.requests.post', return_value=response) as post:
            with self.assertRaisesRegex(RuntimeError, 'code=2002'):
                self.query()
        self.assertEqual(post.call_count, 1)

class TushareTests(unittest.TestCase):
    def test_adjustment_matches_dates_and_units(self):
        from src.research.tushare_data import adjusted_rows
        daily=[{'trade_date':'20261117','open':20,'close':22,'high':24,'low':18,'vol':100},
               {'trade_date':'20261116','open':10,'close':11,'high':12,'low':9,'vol':200}]
        factors=[{'trade_date':'20261117','adj_factor':2}, {'trade_date':'20261116','adj_factor':1}]
        rows=adjusted_rows(daily, factors)
        self.assertEqual(rows[0], ['2026-11-16',5,5.5,6,4.5,200])
        self.assertEqual(rows[-1][2],22)

    def test_missing_adjustment_is_not_raw_fallback(self):
        from src.research.tushare_data import adjusted_rows
        with self.assertRaises(ValueError):
            adjusted_rows([{'trade_date':'20261117'}], [])

    def test_permission_failure_sanitized(self):
        from src.research.tushare_data import TushareResearchClient
        client=TushareResearchClient(token='secret-fixture')
        class Response:
            def raise_for_status(self): pass
            def json(self): return {'code':2002,'msg':'token secret-fixture invalid'}
        from unittest.mock import patch
        with patch('src.research.tushare_data.requests.post', return_value=Response()):
            with self.assertRaisesRegex(RuntimeError, 'code=2002') as caught:
                client.query('daily', {}, '')
        self.assertNotIn('secret-fixture',str(caught.exception))
