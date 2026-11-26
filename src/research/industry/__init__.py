# -*- coding: utf-8 -*-
"""
CAP-06/07：产业热点、证据产业链、公司研究、反证与跟踪池（R-006/R-007）。

禁止复用 Legacy DynamicStockSelector 热度评分作实体证据；
跟踪池不写真实持仓、不下买入指令。
"""

from src.research.industry.company_research import (
    CompanyCandidate,
    CompanyEvidencePort,
    CompanyResearch,
    RoleEvidence,
)
from src.research.industry.constants import (
    ENTITY_SUPPORT_SLOTS,
    FORBIDDEN_TRADE_FIELDS,
    HOTSPOT_INPUT_SLOTS,
    SCHEMA_HOTSPOT_RESULT,
    SCHEMA_SUPPLY_CHAIN_GRAPH,
    SUPPLY_CHAIN_DIMENSIONS,
    DemandClass,
    HotspotStatus,
    VerificationStatus,
)
from src.research.industry.hotspot import HotspotDraftPort, run_hotspot
from src.research.industry.models import (
    HotspotResult,
    IndustryInputView,
    SupplyChainEdge,
    SupplyChainGraph,
    SupplyChainNode,
)
from src.research.industry.pipeline import (
    IndustryOrchestratorRuntime,
    IndustryPipelineResult,
    IndustrySnapshotPort,
    as_r007_consumer_payload,
    build_industry_dag,
    run_industry_pipeline,
)
from src.research.industry.skeptic import SkepticDraftPort, SkepticReport, SkepticReview
from src.research.industry.supply_chain import SupplyChainDraftPort, run_supply_chain
from src.research.industry.thesis import MergedThesisBundle, ThesisBuilder
from src.research.industry.validation import (
    normalize_hotspot_draft,
    normalize_supply_chain_draft,
    reject_trade_fields,
    validate_hotspot_payload,
    validate_supply_chain_payload,
)
from src.research.industry.watchlist_constants import (
    COMPANY_DIMENSIONS,
    SKEPTIC_CLUE_KEYS,
    AssociationStrength,
    ThesisStatus,
    WatchlistCapacityError,
    WatchlistValidationError,
)
from src.research.industry.watchlist_repository import (
    WatchlistMember,
    WatchlistRepository,
    make_idempotency_key,
)
from src.research.industry.workflow import IndustryWatchlistResult, IndustryWatchlistWorkflow

__all__ = [
    # CAP-06
    "SCHEMA_HOTSPOT_RESULT",
    "SCHEMA_SUPPLY_CHAIN_GRAPH",
    "HOTSPOT_INPUT_SLOTS",
    "ENTITY_SUPPORT_SLOTS",
    "SUPPLY_CHAIN_DIMENSIONS",
    "FORBIDDEN_TRADE_FIELDS",
    "DemandClass",
    "HotspotStatus",
    "VerificationStatus",
    "HotspotResult",
    "SupplyChainEdge",
    "SupplyChainNode",
    "SupplyChainGraph",
    "IndustryInputView",
    "HotspotDraftPort",
    "SupplyChainDraftPort",
    "IndustrySnapshotPort",
    "run_hotspot",
    "run_supply_chain",
    "run_industry_pipeline",
    "build_industry_dag",
    "IndustryOrchestratorRuntime",
    "IndustryPipelineResult",
    "as_r007_consumer_payload",
    "normalize_hotspot_draft",
    "normalize_supply_chain_draft",
    "reject_trade_fields",
    "validate_hotspot_payload",
    "validate_supply_chain_payload",
    # CAP-07
    "COMPANY_DIMENSIONS",
    "SKEPTIC_CLUE_KEYS",
    "AssociationStrength",
    "ThesisStatus",
    "WatchlistCapacityError",
    "WatchlistValidationError",
    "CompanyCandidate",
    "CompanyEvidencePort",
    "CompanyResearch",
    "RoleEvidence",
    "SkepticDraftPort",
    "SkepticReport",
    "SkepticReview",
    "MergedThesisBundle",
    "ThesisBuilder",
    "WatchlistMember",
    "WatchlistRepository",
    "make_idempotency_key",
    "IndustryWatchlistResult",
    "IndustryWatchlistWorkflow",
]
