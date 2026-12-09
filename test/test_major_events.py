"""Regression tests for major news transmission into company research."""

import unittest


AS_OF = '2026-12-04T11:30:00+08:00'


def news(identifier='news:hearing', **overrides):
    return {
        'id': identifier,
        'kind': 'news',
        'data_identity': 'real',
        'source': '财经快讯',
        'url': 'https://example.com/news/1',
        'published_at': '2026-12-04T10:00:00+08:00',
        'title': '英伟达CEO黄仁勋出席美国国会关于AI芯片的听证会',
        'content': '会议讨论人工智能芯片出口限制。',
        **overrides,
    }


class MajorEventTest(unittest.TestCase):
    def setUp(self):
        from src.research import major_events
        self.events = major_events

    def test_hearing_propagates_to_distinct_supply_chain_segments(self):
        events = self.events.build_major_events([news()], AS_OF)
        self.assertEqual(events[0]['evidence_ids'], ['news:hearing'])
        for business, segment in [
            ('设计GPU芯片', 'ai_chips'),
            ('制造高性能服务器', 'servers'),
            ('生产高速光模块', 'optical_interconnect'),
            ('研发高多层印制电路板', 'printed_circuit_boards'),
            ('生产PCB板', 'printed_circuit_boards'),
            ('封装CPO器件', 'optical_interconnect'),
        ]:
            with self.subTest(business=business):
                linked = self.events.link_stock_events(events, {
                    'symbol': '000001.SZ', 'company': {'main_business': business}
                }, AS_OF)
                self.assertEqual(linked[0]['relationship'], 'inferred_supply_chain')
                self.assertEqual(linked[0]['matched_sectors'], [segment])
                self.assertEqual(linked[0]['impact_status'], 'unconfirmed')
                self.assertIn(business, linked[0]['stock_basis'][0]['excerpt'])

    def test_unrelated_company_can_have_ai_keywords_in_historical_evidence(self):
        events = self.events.build_major_events([news()], AS_OF)
        stock = {
            'name': '甲医药',
            'company': {'main_business': '肿瘤药物研发'},
            'evidence_catalog': [{'content': 'AI芯片与光模块'}],
            'thesis': {'previous_reports': [{'conclusion': 'AI服务器PCB'}]},
        }
        self.assertEqual(self.events.link_stock_events(events, stock, AS_OF), [])

    def test_future_publication_availability_and_observation_are_excluded(self):
        cutoff = '2026-12-04T12:00:00+08:00'
        for field in ['published_at', 'available_at', 'observed_at']:
            with self.subTest(field=field):
                self.assertEqual(self.events.build_major_events([news(**{field: cutoff})], AS_OF), [])

    def test_rumor_duplicate_reposts_contribute_one_evidence_id(self):
        original = news(title='传闻英伟达AI芯片出口许可或将收紧')
        repost = dict(original, id='news:repost', title='【转载】传闻英伟达AI芯片出口许可或将收紧',
                      source='转载媒体', url='https://example.org/reposts/2')
        events = self.events.build_major_events([repost, original], AS_OF)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['verification'], 'unverified')
        self.assertEqual(events[0]['evidence_ids'], ['news:hearing'])
        self.assertEqual(events, self.events.build_major_events([original, repost], AS_OF))

    def test_syndicated_bracket_headline_deduplicates_underlying_article(self):
        original = news(content='美国芯片公司在国会听证会上就人工智能芯片出口限制接受质询。')
        mirror = dict(original, id='news:mirror', url='https://example.net/mirror',
                      title='【' + original['title'] + '】' + original['content'],
                      content='【' + original['title'] + '】' + original['content'])
        events = self.events.build_major_events([mirror, original], AS_OF)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['evidence_ids'], ['news:hearing'])

    def test_hearing_color_does_not_enter_material_event_stream(self):
        record = news(title='黄仁勋抵达国会山参加公开听证会', content='他从会议室后方进入大楼。')
        self.assertEqual(self.events.build_major_events([record], AS_OF), [])

    def test_old_policy_is_background_and_unrelated_to_ai_chain(self):
        record = news(title='药品监管新规正式发布', content='药品注册要求调整。',
                      published_at='2026-11-25T10:00:00+08:00')
        events = self.events.build_major_events([record], AS_OF)
        self.assertEqual(events[0]['timing'], 'background')
        self.assertEqual(self.events.link_stock_events(events, {'industry': '光模块'}, AS_OF), [])
        self.assertEqual(len(self.events.link_stock_events(events, {'industry': '医药制造'}, AS_OF)), 1)

    def test_unrelated_hearing_cannot_bridge_from_incidental_ai_mention(self):
        record = news(title='国会举行医药听证会', content='讨论药品监管。同日英伟达股价上涨。')
        events = self.events.build_major_events([record], AS_OF)
        self.assertEqual(self.events.link_stock_events(events, {'industry': '光模块'}, AS_OF), [])

    def test_assessments_require_same_event_evidence_and_full_coverage(self):
        events = self.events.build_major_events([news()], AS_OF)
        assessment = {
            'event_id': events[0]['event_id'],
            'status': 'uncertain',
            'reason': '仍待观察政策落地以及公司订单披露',
            'evidence_ids': ['news:hearing'],
        }
        valid_ids = {'news:hearing', 'news:other'}
        self.events.validate_event_assessments({'event_assessments': [assessment]}, events, valid_ids)
        for invalid in [[], [assessment, assessment], [dict(assessment, evidence_ids=['news:other'])],
                        [dict(assessment, evidence_ids=['news:hearing', 'missing'])]]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.events.validate_event_assessments({'event_assessments': invalid}, events, valid_ids)


def test_nested_future_business_cannot_establish_event_exposure():
    from src.research.major_events import build_major_events, link_stock_events
    events = build_major_events([news()], AS_OF)
    stock = {'symbol':'000001.SZ','business_model':{'production':{
        'description':'AI服务器', 'collected_at':'2026-12-04T12:00:00+08:00'}}}
    assert link_stock_events(events, stock, AS_OF) == []
    stock['business_model']['production']['collected_at'] = '2026-12-04T10:00:00+08:00'
    assert link_stock_events(events, stock, AS_OF)
