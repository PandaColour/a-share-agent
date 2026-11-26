import unittest

class DraftTests(unittest.TestCase):
    def validate(self, rows, role='PRICE'):
        from src.research.live_agents import validate_role_rows
        return validate_role_rows(rows, role, ['000001.SZ'], {'000001.SZ': {'bars:000001.SZ', 'company:000001.SZ'}})

    def valid(self):
        return {'symbol':'000001.SZ','direction':'NEUTRAL','conclusion':'range', 'evidence_ids':['bars:000001.SZ'], 'predicted_return_5d_pct':1.0,'forecast_range_5d_pct':[-2.0,3.0], 'scenarios':{'bull':[1,3],'base':[-1,1],'bear':[-3,-1]}}

    def test_accepts_complete_prediction(self):
        self.assertEqual(self.validate([self.valid()])['000001.SZ']['predicted_return_5d_pct'], 1.0)

    def test_rejects_missing_stock(self):
        with self.assertRaises(ValueError): self.validate([])

    def test_rejects_nonfinite_forecast(self):
        row=self.valid(); row['predicted_return_5d_pct']=float('nan')
        with self.assertRaises(ValueError): self.validate([row])

    def test_rejects_invented_evidence(self):
        row=self.valid(); row['evidence_ids']=['invented']
        with self.assertRaises(ValueError): self.validate([row])

    def test_rejects_duplicate_stock(self):
        with self.assertRaises(ValueError): self.validate([self.valid(),self.valid()])

    def test_rejects_reversed_range(self):
        row=self.valid(); row['forecast_range_5d_pct']=[3,-2]
        with self.assertRaises(ValueError): self.validate([row])

    def test_rejects_string_boolean(self):
        row={'symbol':'000001.SZ','conclusion':'reason','evidence_ids':['company:000001.SZ'],'monitor_recommended':'false','horizon_trading_days':60,'invalidation_conditions':['orders slow']}
        with self.assertRaises(ValueError): self.validate([row], 'INDUSTRY')


def test_live_roles_require_report_narratives(tmp_path):
    from types import SimpleNamespace
    from src.research.live_agents import LiveResearchAgents
    from src.research.report_narratives import BUSINESS_MODEL_SHAPE
    import pytest

    for role, key, valid in (
        ('EVENT', 'business_model', dict.fromkeys(BUSINESS_MODEL_SHAPE, 'evidence-based business description')),
        ('PRICE', 'prediction_reason', 'price evidence, catalysts and risks'),
    ):
        row = DraftTests().valid()
        row['thesis_assessment'] = {'status': 'UNAVAILABLE', 'reason': '缺少原始假设', 'evidence_ids': []}
        runtime = SimpleNamespace(execute=lambda *a, **kw: SimpleNamespace(
            status=SimpleNamespace(value='SUCCESS'), payload={'stocks':[row]}))
        agents = LiveResearchAgents(tmp_path/role, runtime=runtime)
        args = dict(context={'snapshot_id':'s','as_of':'2026-11-20'},
                    symbols=['000001.SZ'], evidence_ids={'000001.SZ':{'bars:000001.SZ'}})
        with pytest.raises(ValueError, match=key):
            agents.run_role(role, **args)
        row[key] = valid
        assert agents.run_role(role, **args)['000001.SZ'][key] == valid
