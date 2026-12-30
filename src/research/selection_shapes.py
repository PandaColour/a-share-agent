"""Agent-facing contracts; descriptive placeholders are instructions, not data."""
from src.research.report_narratives import BUSINESS_MODEL_SHAPE

HOTSPOT_SHAPE = {'market_summary':'本轮新闻/社交注意力概览、为何现在热与主题传导方向；大盘仅作背景', 'hotspots':[
    {'id':'h1','name':'归纳后的产业/消费主题，非单条个股公告标题','hotspot_type':'REAL_DEMAND/SUPPLY_CHANGE/CAPEX/POLICY/FINANCIAL_EVENT/SPECULATION',
     'attention':{'summary':'当前注意力集中在哪里，实际来源覆盖范围','why_now':'新闻与社交讨论为什么在当前聚焦这个主题',
                  'news_evidence_ids':['真实新闻ID'],'social_evidence_ids':['真实社交热榜ID，没有则空数组并说明']},
     'demand_status':'SUPPORTED/HYPOTHESIS/UNKNOWN','heat_reason':'变化来源、证据与反证',
     'business_model':BUSINESS_MODEL_SHAPE,'evidence_ids':['相关真实证据ID，至少包含一条kind=news新闻'],
     'observations':[{'claim':'可核查事实或明确推断','kind':'FACT/INFERENCE/HYPOTHESIS','evidence_ids':['已有ID']}],
     'missing_information':['资料缺口']}]}

INDUSTRY_SHAPE = {'supply_chains':[{'hotspot_id':'h1','trigger_node_id':'热点变化的起点节点ID，无图时null',
    'production_inputs':[{'name':'上游材料/设备/技术/服务','mechanism':'如何投入当前热点，可能受益或受限在哪里','evidence_ids':['已有ID']}],
    'consumption_outputs':[{'name':'下游使用者/应用/消费场景','mechanism':'谁消费、需求如何传导','evidence_ids':['已有ID']}],
    'next_hotspots':[{'name':'可能接力的下一产业主题','side':'PRODUCTION/CONSUMPTION',
        'transmission_path':'当前关注→生产或消费变化→下一主题','trigger':'需要发生的具体条件',
        'verification':'接下来查什么来判断成立','risks':['阻断条件'],'evidence_ids':['已有ID']}],
    'nodes':[{'id':'demand','name':'终端需求主体','role':'DEMAND/PRODUCTION/INPUT/CONSUMPTION'}],
    'edges':[{'id':'e1','from_node':'已定义节点ID','to_node':'另一个已定义节点ID',
              'mechanism':'需求或供给变化如何传导，可能不成立的条件',
              'transmission_days':None,
              'demand_elasticity':{'value':None,'unit':'弹性定义与量纲','basis':'测量来源或尚无法估计的原因','evidence_ids':[]},
              'constraints':['库存、闲置产能、替代、价格、份额等制约'],
              'evidence_ids':['支持传导事实起点的真实ID，所有status均须非空'],'confidence':'low/medium/high',
              'status':'SUPPORTED/HYPOTHESIS/UNVERIFIED','observables':['可以验证该边的实际指标']}],
    'missing_information':['缺少传导证据时说明，必要时nodes/edges为空']}]}

COMPANY_SHAPE = {'candidates':[{'symbol':'上市目录代码','hotspot_ids':['h1'],
    'hotspot_roles':[{'hotspot_id':'h1','side':'PRODUCTION/CONSUMPTION','business_link':'明确属于该热点哪一端、具体提供或消费什么',
                      'evidence_ids':['同公司真实业务证据ID']}],
    'quarter_outlook':{'status':'SCENARIO/INSUFFICIENT_EVIDENCE','reference_date':None,'reference_close':None,
        'direction':'UP/DOWN/RANGE/UNCERTAIN','return_range_pct':None,
        'reason':'未来三自然月价格情景的推导理由；不足则说明缺口，不输出五日预测',
        'assumptions':['条件情景成立的假设'],'catalysts':['季度内可观察催化'],'risks':['反向变化'],
        'evidence_ids':['真实同股业务和多期价格引用，证据不足可空']},
    'chain_refs':[{'hotspot_id':'h1','edge_ids':['按传导顺序排列的连续边ID'],
                   'beneficiary_node_id':'路径终点：该公司实际业务所处环节'}],
    'selection_reason':'下一阶段可能成为热点的真实业务路径、条件与不确定性；仅为观察资格',
    'next_stage_catalyst':'下一阶段可能触发的订单/产业价格/盈利变化及观测条件，不是股价预测',
    'business_model':BUSINESS_MODEL_SHAPE,
    'business_exposure':{'revenue_pct':None,'profit_pct':None,'basis':'分部收入利润来源、期间或未知原因','evidence_ids':[]},
    'expectation_gap':{'status':'UNDERPRICED/PARTLY_PRICED/PRICED_IN/UNKNOWN',
        'analysis':'对比业务变化、可得时点、历史价格/估值反应；不能以低价或单日下跌代替预期差',
        'price_evidence_ids':['已有同股行情或估值证据；不足可空并说明'],'business_evidence_ids':['业务变化证据']},
    'catalyst_horizon_days':None,
    'verification_plan':[{'indicator':'观测指标','expected_change':'期望变化及失效阈值','check_after_days':30,'evidence_ids':['已有ID']}],
    'company_roles':['producer/consumer/service_provider（允许多标签）'],
    'evidence_quality':'low/medium/high','missing_information':['缺口'],
    'invalidation_conditions':['明确失效条件'],'evidence_ids':['已有ID'],
    'key_claims':[{'id':'c1','claim':'业务事实或传导推断，原子主张','kind':'FACT/INFERENCE/HYPOTHESIS',
                   'critical':True,'evidence_ids':['支持该主张的已有ID']}]}]}

SKEPTIC_SHAPE = {'reviews':[{'symbol':'提案代码','verdict':'APPROVE/PENDING/REJECT',
    'financial_review':{'latest_period':'financial_baseline.latest_period，YYYYMMDD；未知null',
        'latest_evidence_ids':['最新fina_indicator与对应官方报告原文ID'],
        'segment_status':'VERIFIED/UNKNOWN','segment_reason':'公司相关分部收入/毛利/变化，注明期间、原文页码；未读取不等于未披露',
        'segment_evidence_ids':['分部披露原文ID']},
    'invalidation_reviews':[{'condition':'逐字复制候选每条invalidation_conditions，全部覆盖',
        'status':'TRIGGERED/NOT_TRIGGERED/PENDING/UNKNOWN',
        'reason':'已有关键事实是否反证；未来催化尚未发生仅PENDING，注明验证窗口，不等于失效',
        'evidence_ids':['同公司原始证据ID']}],
    'quarter_review':{'status':'PASS/INSUFFICIENT_EVIDENCE','reason':'独立复核季度价格区间依据，非观察资格门槛',
                      'evidence_ids':['支持情景的同公司业务与多期价格证据；不足可空']},
    'reason':'是否值得持续观察及关键依据；预期差/催化日期未知仅列跟踪事项，不代表买入','evidence_ids':['已有ID'],
    'checks':{k:'PASS/UNKNOWN/FAIL' for k in ('business_link','transmission','expectation_gap','timing')},
    'claim_reviews':[{'claim_id':'提案每个key_claims.id，全部覆盖','status':'SUPPORTED/UNVERIFIED/CONTRADICTED',
                      'reason':'逐主张核查，不可笼统赞成','evidence_ids':['已有ID']}],
    'counter_evidence':[{'claim':'反向事实或风险及其含义','evidence_ids':['已有ID']}],
    'required_followup':['尚需验证的指标与条件']}]}

SHAPES = {'HOTSPOT':HOTSPOT_SHAPE,'INDUSTRY':INDUSTRY_SHAPE,'COMPANY':COMPANY_SHAPE,'SKEPTIC':SKEPTIC_SHAPE}


def selection_shape(role, version=4):
    """Versioned instructions keep archived v4 runs replayable."""
    from copy import deepcopy
    shape = deepcopy(SHAPES[role])
    if version >= 5 and role == 'COMPANY':
        shape['company_screening'] = [{
            'hotspot_id': 'h1',
            'excluded': [{'symbol': '核查后未提案的上市代码',
                          'category': 'UNRELATED/UNVERIFIED_BUSINESS/NO_DEMAND_SIGNAL/COUNTER_EVIDENCE',
                          'reason': '该公司未提案的具体业务原因、缺口或反证',
                          'evidence_ids': ['点名原文或同股业务证据ID']}],
            'search_terms': ['确实未匹配时填写目录检索词，其他情况空数组'],
            'no_match_reason': None,
        }]
        shape['candidates'][0]['event_watch'] = {
            'hotspot_id': '关联热点ID，仅事件驱动待验证时填本对象，常规提案整个字段填null',
            'demand_signal': '已发生的需求变化迹象',
            'pending_confirmation': '尚未兑现的订单、收入等及核验条件',
            'evidence_ids': ['该热点company_search.evidence_ids中的新闻或政策ID']}
    if version < 5 or role != 'HOTSPOT':
        return shape
    shape['market_context'] = {
        'domestic_summary': '大盘评论的分歧、样本范围；缺口如实说明',
        'policy_summary': '中央、北京、上海、深圳政策阶段及产业影响；未采到不等于没有政策',
        'us_summary': '最近已完成美股常规盘的实际交易日期、指数及行业分化和A股传导条件',
        'evidence_ids': ['支持背景判断的真实ID，无可得数据则空数组并说明缺口'],
    }
    shape['attention_topics'] = [{
        'id': 'a1', 'name': '语义聚合的市场关注主题', 'aliases': ['同一主题的其他叫法'],
        'summary': '关注原因、来源范围和意见分歧，不把讨论当事实',
        'industry_themes': ['可能映射的具体产业子主题'],
        'neutral_case': [{'claim': '中性或条件性观点，无则空数组', 'evidence_ids': ['真实ID']}],
        'catalysts': [{'claim': '当前催化、已发生或待发生的具体条件', 'evidence_ids': ['真实ID']}],
        'bull_case': [{'claim': '看多观点或驱动，非既定事实', 'evidence_ids': ['真实ID']}],
        'bear_case': [{'claim': '看空观点或约束', 'evidence_ids': ['真实ID']}],
        'evidence_ids': ['归属于主题的评论和其他证据ID，覆盖两个窗口的全部相关评论'],
        'research_status': 'DISCOVERED/NEEDS_VERIFICATION/RESEARCHABLE',
        'missing_information': ['待补事实或商业传导资料'],
    }]
    hotspot = shape['hotspots'][0]
    hotspot['attention_topic_id'] = 'attention_topics中对应id'
    hotspot['evidence_ids'] = ['真实证据ID，至少一条相关kind=news或policy事实起点']
    hotspot['attention']['news_evidence_ids'] = ['相关新闻ID，政策单独驱动可空']
    hotspot['attention']['policy_evidence_ids'] = ['相关官方政策ID，无则空']
    hotspot['attention']['commentary_evidence_ids'] = ['相关市场评论ID，无则空']
    return shape
