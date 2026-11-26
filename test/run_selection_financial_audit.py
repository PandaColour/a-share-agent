"""Re-audit an archived candidate using real official evidence, without editing the pool."""
import argparse
import hashlib
import json
from pathlib import Path
from src.research.market_selection import MarketSelectionAgents
from src.research.selection_financials import collect_financial_baselines
from src.research.selection_contracts import validate_reviews


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',required=True)
    parser.add_argument('--symbol',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    path=Path(args.report).resolve(); before=path.read_bytes();report=json.loads(before)
    candidate=next(r for r in report['stocks'] if r['symbol']==args.symbol)
    root=Path(args.output).resolve();root.mkdir(parents=True,exist_ok=False)
    snapshot=json.loads((Path(report['research_artifacts'])/'base/market.json').read_text())
    catalog={r['id']:r for r in candidate['thesis']['evidence_catalog']}
    # Published rows also carry a full frozen thesis/catalog. Proposals sent to
    # SKEPTIC must use the compact COMPANY contract, not embed that catalog twice.
    candidate={k:v for k,v in candidate.items() if k not in {
        'thesis','review','skeptic_reason','quarter_outlook_proposal','monitor_reason'}}
    collect_financial_baselines([candidate],catalog,root/'financial_verification',snapshot['as_of'])
    print('financial_baseline',json.dumps(candidate['financial_baseline'],ensure_ascii=False),flush=True)
    selector=MarketSelectionAgents(root,settings={'default_backend':'dsh','role_backends':{}})
    context={'market':snapshot['market'],'news':snapshot['news'],'hotspots':report['hotspots'],
             'supply_chains':report['supply_chains'],'proposals':[candidate]}
    reviews=selector._validated_stage('SKEPTIC',snapshot,context,catalog,
        lambda p:validate_reviews(p,[candidate],catalog,as_of=snapshot['as_of']))
    outcome={'source_report':str(path),'source_sha256':hashlib.sha256(before).hexdigest(),
             'data_identity':'real','symbol':args.symbol,'financial_baseline':candidate['financial_baseline'],
             'review':reviews[args.symbol]}
    (root/'audit.json').write_text(json.dumps(outcome,ensure_ascii=False,indent=2))
    assert path.read_bytes()==before
    print('audit',reviews[args.symbol]['verdict'],reviews[args.symbol]['gate_reasons'],flush=True)

if __name__=='__main__':
    main()
