"""Four independent research stages: changes → transmission → companies → falsification."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo
from hashlib import sha256
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from src.agents.runtime import AgentRuntime
from src.agents.prompts import render_prompt
from src.utils.hold_stock_io import atomic_write_text
from src.utils.app_config import load_app_config
from src.research.contracts.task import AgentTask
from src.research.selection_contracts import validate_hotspots, validate_chains, validate_candidates, validate_reviews
from src.research.selection_evidence import base_catalog, add_supplements, evidence_index, attach_thesis
from src.research.selection_shapes import selection_shape
from src.research.company_screening import company_search, validate_screening
from src.research.agent_settings import SELECTION_ROLES, validate_agent_settings


class MarketSelectionAgents:
    def __init__(self, output_dir, *, settings, runtime=None, resume_dir=None, review_feedback=None,
                 financial_collector=None, operating_collector=None):
        settings = validate_agent_settings(settings)
        self.output_dir = Path(output_dir)
        self.runtime = runtime or AgentRuntime()
        from src.research.selection_financials import collect_financial_baselines
        self.financial_collector = financial_collector or collect_financial_baselines
        from src.research.ths_operating import collect_operating
        self.operating_collector = operating_collector
        if operating_collector is None and runtime is None:
            self.operating_collector = collect_operating
        self.review_feedback = review_feedback or {'status':'UNAVAILABLE','lessons':[]}
        self.supplemental_evidence = {}
        self.role_backends = {role:settings['role_backends'].get(role, settings['default_backend']) for role in SELECTION_ROLES}
        self.role_reports = {}
        self.stage_attempts = []
        self._resume_active = resume_dir is not None
        self._fixed_replay = resume_dir is not None
        self.clock = lambda: datetime.now(ZoneInfo('Asia/Shanghai'))
        self._task_namespace = '-resume-' + uuid4().hex[:8] if resume_dir is not None else ''
        self._resume_snapshot = self._resume_info = None
        self._resume_payloads = {}
        if resume_dir is not None:
            from src.research.selection_resume import load_selection_resume
            self._resume_snapshot, self._resume_info = load_selection_resume(resume_dir)
            self._resume_payloads = json.loads(self._read_frozen_file('role_reports.json'))

    def _read_frozen_file(self, relative):
        raw = (Path(self._resume_info['resume_from'])/relative).read_bytes()
        if sha256(raw).hexdigest() != self._resume_info['resume_file_hashes'].get(str(relative)):
            raise ValueError('续跑来源在核验后发生变化，禁止混用不同版本')
        return raw.decode('utf-8')

    def _execute(self, role, snapshot, context, catalog, *, repair=0):
        suffix = f'-repair-{repair}' if repair else ''
        task_dir = self.output_dir / 'agents' / (role.lower() + suffix)
        task_dir.mkdir(parents=True, exist_ok=True)
        if (task_dir / 'result.json').exists():
            raise ValueError('禁止复用旧选股结果目录')
        if self._resume_active and repair == 0:
            original = self._resume_info['resume_stage_dirs'].get(role)
            if original:
                payload = deepcopy(self._resume_payloads[role])
                audit = {'origin':'replayed', 'role':role, 'source_workspace':original,
                         'source_run':self._resume_info['resume_from'],
                         'source_hashes':self._resume_info['resume_file_hashes']}
                atomic_write_text(task_dir/'replay_audit.json', json.dumps(audit, ensure_ascii=False, indent=2))
                # Preserve the original reply, but never copy its session into the new run.
                relative = Path(original).relative_to(self._resume_info['resume_from'])/'result.json'
                atomic_write_text(task_dir/'result.json', self._read_frozen_file(relative))
                self.stage_attempts.append(audit)
                print(f'[选股/{role}] 读取已归档真实返回，重新执行当前业务校验', flush=True)
                return payload
            self._resume_active = False
        task = AgentTask(task_id=f"{snapshot['snapshot_id']}-{role}{self._task_namespace}{suffix}", role=role,
            snapshot_id=snapshot['snapshot_id'], as_of=snapshot['as_of'], output_dir=str(task_dir),
            agent_type=self.role_backends[role], timeout_seconds=None,
            metadata={'research_symbols':[row['ts_code'] for row in snapshot['universe']],
                      'live_research':self._live_research,
                      **({'allow_payload_file': True} if snapshot.get('attention_version', 4) >= 5 else {})})
        context = dict(context, evidence_index=evidence_index(catalog, self._evidence_cutoff),
                       research_timing={'mode': 'live' if self._live_research else 'fixed',
                           'snapshot_as_of': snapshot['as_of'], 'evidence_cutoff': self._evidence_cutoff,
                           'note': '实时研究补采的当前资料按实际采集时间核验，不回填到初始快照；固定研究与回放严格遵守原截止时间。'},
                       evidence_catalog_path='inputs/evidence_catalog.json', base_data_path='inputs/base_data.json')
        def save(path, value):
            atomic_write_text(task_dir/path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        save('inputs/context.json', context)
        save('inputs/evidence_catalog.json', list(catalog.values()))
        save('inputs/base_data.json', snapshot)
        version = snapshot.get('attention_version', 4)
        template = dict(task_id=task.task_id, snapshot_id=task.snapshot_id, as_of=task.as_of, **selection_shape(role, version))
        if context.get('major_events'):
            from src.research.event_context import EVENT_ASSESSMENT_SHAPE
            template['event_assessments'] = EVENT_ASSESSMENT_SHAPE
            if role == 'SKEPTIC':
                template['reviews'][0]['event_assessments'] = EVENT_ASSESSMENT_SHAPE
        prompt_context = context
        if version >= 5:
            from src.research.selection_input_package import write_input_package
            prompt_context = write_input_package(task_dir, context, catalog, role=role)
        prompt = render_prompt('market_selection', instruction=render_prompt('select_' + role.lower()),
            shape=json.dumps(template, ensure_ascii=False),
            context=json.dumps(prompt_context, ensure_ascii=False, separators=(',', ':'), allow_nan=False))
        print(f'[选股/{role}] 开始独立产业研究', flush=True)
        self.stage_attempts.append({'origin':'executed', 'role':role, 'task_id':task.task_id,
                                    'workspace':str(task_dir), 'repair_attempt':repair})
        result = self.runtime.execute(task, message=prompt)
        if result.status.value != 'SUCCESS' or not result.payload:
            raise RuntimeError(f'{role} 选股失败：{getattr(result, "error_message", None) or result.status}')
        return result.payload

    def _record_payload(self, role, payload, catalog):
        supplements = payload.get('supplemental_evidence', [])
        add_supplements(catalog, supplements)
        gathered = self.supplemental_evidence.setdefault(role, [])
        known = {record['id'] for record in gathered}
        gathered.extend(record for record in supplements if record['id'] not in known)
        self.role_reports[role] = payload
        atomic_write_text(self.output_dir/'role_reports.json', json.dumps(self.role_reports, ensure_ascii=False, indent=2, allow_nan=False))

    def _validated_stage(self, role, snapshot, context, catalog, validate):
        """Schema errors start a new task/session; missing facts are never filled by Python."""
        retries = load_app_config()['agent_max_retries']
        for attempt in range(retries + 1):
            payload = self._execute(role, snapshot, context, catalog, repair=attempt)
            self._advance_cutoff(snapshot)
            folder = role.lower() + (f'-repair-{attempt}' if attempt else '')
            audit = self.output_dir/'agents'/folder/'contract_validation.json'
            try:
                self._record_payload(role, payload, catalog)
                if context.get('major_events'):
                    from src.research.major_events import validate_event_assessments
                    validate_event_assessments(payload, context['major_events'], set(catalog))
                    if role == 'SKEPTIC':
                        for review in payload.get('reviews', []):
                            linked = context.get('stock_major_events', {}).get(review.get('symbol'), [])
                            if linked:
                                validate_event_assessments(review, linked, set(catalog))
                result = validate(payload)
            except ValueError as exc:
                # A changed upstream answer invalidates every downstream archived reply.
                self._resume_active = False
                atomic_write_text(audit, json.dumps({'ok':False, 'error':str(exc)}, ensure_ascii=False, indent=2))
                if attempt == retries:
                    raise
                print(f'[选股/{role}] 业务结构校验失败，新建会话修正：{exc}', flush=True)
                context = dict(context, validation_feedback={
                    'instruction':'上一轮真实返回未通过业务校验。请核查全部字段，修正结构后重新返回完整结果；不得编造事实或为通过审核改变未知状态。优先复用现有证据，不重复采集。',
                    'error':str(exc), 'previous_payload':payload})
            else:
                atomic_write_text(audit, json.dumps({'ok':True, 'repair_attempt':attempt,
                    'snapshot_as_of':snapshot['as_of'], 'research_cutoff':self._evidence_cutoff,
                    'validated_at':self.clock().isoformat()}, indent=2))
                return result

    def _validate_hotspot_stage(self, payload, catalog, version):
        result = validate_hotspots(payload, catalog, as_of=self._evidence_cutoff, version=version)
        if version >= 5:
            from src.research.attention_topics import validate_topic_payload
            validate_topic_payload(payload, catalog, self._evidence_cutoff)
        return result

    def _advance_cutoff(self, snapshot):
        if not self._live_research:
            return
        from src.research.industrial_evidence import cutoff_datetime
        now = self.clock()
        original = cutoff_datetime(snapshot['as_of'])
        if now.date() != original.date() or now < cutoff_datetime(self._evidence_cutoff):
            raise ValueError('实时研究跨日或时钟回退，请重新采集快照')
        # Host clock, never a model-supplied timestamp. Source dates and
        # collected_at remain intact; fixed replay must never advance this.
        self._evidence_cutoff = now.isoformat()

    def _collect_operating(self, candidates, catalog, snapshot):
        if not self._live_research or self.operating_collector is None:
            return []
        from src.research.evidence_scope import evidence_available_at, is_business_evidence
        records, sources = [], []
        for candidate in candidates:
            symbol = candidate['symbol']
            record, source = self.operating_collector(symbol, self.output_dir/'operating_verification')
            records.append((symbol, record))
            sources.append(source)
        if candidates:
            self._advance_cutoff(snapshot)
        for (symbol, record), source in zip(records, sources):
            if record and is_business_evidence(record, symbol) and evidence_available_at(record, self._evidence_cutoff):
                catalog[record['id']] = record
                source['evidence_ids'] = [record['id']]
        return sources

    def select(self, snapshot):
        self._evidence_cutoff = (self._resume_info or {}).get('resume_research_cutoff', snapshot['as_of'])
        self._live_research = snapshot.get('collection_mode') == 'live' and not self._fixed_replay
        if self._resume_snapshot is not None and snapshot != self._resume_snapshot:
            raise ValueError('续跑输入与已核验的冻结快照不一致')
        version = 5 if snapshot.get('attention_version') == 5 else 4
        if snapshot.get('data_identity') != 'real' or not (snapshot.get('news') or (version >= 5 and snapshot.get('policies'))) or not snapshot.get('market'):
            raise ValueError('选股需要真实大盘与最新新闻，禁止模拟或空资料')
        universe = {row['ts_code']:row for row in snapshot['universe']}
        if not universe:
            raise ValueError('真实上市股票目录为空')
        catalog = base_catalog(snapshot)
        from src.research.major_events import build_major_events, link_stock_events
        all_events = build_major_events(list(catalog.values()), self._evidence_cutoff)
        major_events = all_events[:12]
        from src.research.review_scope import filter_review_feedback, hotspot_names
        base = {'market':snapshot['market'], 'news':snapshot['news'],
                'social_attention':snapshot.get('social_attention', []),
                'attention_sources':snapshot.get('attention_sources', []), 'review_feedback':filter_review_feedback(self.review_feedback),
                'major_events':major_events,
                'major_event_coverage':{'candidates':len(all_events), 'included':len(major_events),
                    'note':'优先展示近期重大事件；候选规则非全市场穷举，完整新闻仍可审阅，遗漏不等于没有风险'}}
        if version >= 5:
            base.update({key:snapshot.get(key, [] if key != 'us_market_context' else {}) for key in (
                'commentary','policies','overseas_market','context_sources','attention_history','concept_directory','us_market_context')})
            base['attention_history'] = [{k:v for k,v in entry.items() if k != 'evidence_catalog'}
                                         for entry in snapshot.get('attention_history', [])]
            base['attention_version'] = 5
        summary, hotspots = self._validated_stage('HOTSPOT', snapshot, base, catalog,
                                                  lambda p:self._validate_hotspot_stage(p, catalog, version))
        attention = {}
        if version >= 5:
            from src.research.attention_topics import assemble_attention
            attention = assemble_attention(self.role_reports['HOTSPOT'], hotspots, snapshot, catalog, self._evidence_cutoff)
            base.update(attention)
        base['review_feedback'] = filter_review_feedback(self.review_feedback, hotspots=hotspot_names({'hotspots':hotspots}))
        chains = self._validated_stage('INDUSTRY', snapshot, dict(base, hotspots=hotspots), catalog,
                                       lambda p:validate_chains(p, hotspots, catalog, as_of=self._evidence_cutoff))
        directory = {}
        for row in universe.values():
            directory.setdefault(row.get('industry') or '未分类', []).append([row['ts_code'], row['name']])
        company_context = dict(base, hotspots=hotspots, supply_chains=chains, listed_stocks_by_industry=directory)
        if version >= 5:
            company_context['company_search'] = company_search(
                hotspots, chains, attention['attention_topics'], universe, catalog, self._evidence_cutoff)

        def validate_companies(payload):
            rows = validate_candidates(payload, hotspots, chains, universe, catalog, as_of=self._evidence_cutoff)
            screening = validate_screening(payload, rows, company_context['company_search'], universe,
                                           catalog, self._evidence_cutoff) if version >= 5 else {}
            return rows, screening

        candidates, screening = self._validated_stage('COMPANY', snapshot, company_context, catalog, validate_companies)
        if screening:
            base['company_screening'] = screening
        base['review_feedback'] = filter_review_feedback(self.review_feedback, symbols=[r['symbol'] for r in candidates],
            hotspots=hotspot_names({'hotspots':hotspots}))
        self.financial_collector(candidates, catalog, self.output_dir/'financial_verification', snapshot['as_of'])
        operating_sources = self._collect_operating(candidates, catalog, snapshot)
        stock_major_events = {row['symbol']:link_stock_events(all_events, row, self._evidence_cutoff)
                              for row in candidates}
        # Fresh host financial evidence invalidates a replayed SKEPTIC approval.
        self._resume_active = False
        reviews = self._validated_stage('SKEPTIC', snapshot, dict(base, hotspots=hotspots, supply_chains=chains,
            proposals=candidates, operating_sources=operating_sources,
            stock_major_events=stock_major_events), catalog,
            lambda p:validate_reviews(p, candidates, catalog, as_of=self._evidence_cutoff))
        accepted, pending, rejected = [], [], []
        for row in candidates:
            attention_context = None
            if version >= 5:
                topic_ids = {h.get('topic_id') for h in hotspots if h['id'] in row['hotspot_ids']}
                attention_context = {'market_context': attention['market_context'],
                    'attention_topics': [t for t in attention['attention_topics'] if t['topic_id'] in topic_ids]}
            candidate = attach_thesis(row, reviews[row['symbol']], hotspots, chains, catalog,
                                      attention_context=attention_context)
            candidate['major_events'] = stock_major_events[row['symbol']]
            candidate['thesis']['major_events'] = deepcopy(candidate['major_events'])
            candidate['thesis'].update(as_of=self._evidence_cutoff, snapshot_as_of=snapshot['as_of'], snapshot_id=snapshot['snapshot_id'])
            {'APPROVE':accepted, 'PENDING':pending, 'REJECT':rejected}[candidate['review']['verdict']].append(candidate)
        if version >= 5:
            frozen = self.output_dir/'evidence_catalog.json'
            atomic_write_text(frozen, json.dumps(list(catalog.values()), ensure_ascii=False, indent=2))
            package = {'path':str(frozen.resolve()), 'sha256':sha256(frozen.read_bytes()).hexdigest()}
            for candidate in accepted + pending + rejected:
                candidate['thesis']['shared_evidence_package'] = dict(package)
        for hotspot in hotspots:
            hotspot['selected_symbols'] = [r['symbol'] for r in accepted if hotspot['id'] in r['hotspot_ids']]
            if hotspot['id'] in screening:
                audit = screening[hotspot['id']]
                audit['reviewed'] = [
                    dict(symbol=r['symbol'], name=r['name'], verdict=reviews[r['symbol']]['verdict'],
                         reason=reviews[r['symbol']]['reason'], gate_reasons=reviews[r['symbol']]['gate_reasons'])
                    for r in candidates if hotspot['id'] in r['hotspot_ids']]
                hotspot['company_screening'] = audit
        return {'market_summary':summary, 'hotspots':hotspots, 'supply_chains':chains, 'report_version':version, **attention,
                'major_events':major_events, 'major_event_coverage':base['major_event_coverage'],
                'event_assessments':{role:payload.get('event_assessments', []) for role,payload in self.role_reports.items()},
                'snapshot_as_of':snapshot['as_of'], 'research_cutoff':self._evidence_cutoff,
                'selected_stocks':accepted, 'pending_candidates':pending, 'rejected_candidates':rejected,
                'research_theses':[r['thesis'] for r in accepted+pending+rejected],
                'reviews':list(reviews.values()), 'operating_sources':operating_sources, 'supplemental_evidence':self.supplemental_evidence,
                'stage_attempts':self.stage_attempts}
