# -*- coding: utf-8 -*-
"""R-016 真实验证常量：结果标签、原因码、恢复责任。"""

from __future__ import annotations

# AC-05 四类互斥结果标签（不平行扩展 CAP-01 RECORD_KINDS）
RESULT_LABEL_REAL_FORWARD = "real_forward"
RESULT_LABEL_HISTORICAL_REPLAY = "historical_replay"
RESULT_LABEL_POST_HOC_LLM = "post_hoc_llm"
RESULT_LABEL_MOCK = "mock"

RESULT_LABELS = frozenset(
    {
        RESULT_LABEL_REAL_FORWARD,
        RESULT_LABEL_HISTORICAL_REPLAY,
        RESULT_LABEL_POST_HOC_LLM,
        RESULT_LABEL_MOCK,
    }
)

# 记录到档案 meta / 报告用
META_RESULT_LABEL = "result_label"
META_EVIDENCE_TIER = "evidence_tier"

# 缺口/失败原因码（AC-01/02；缺配置 ≠ 服务故障 ≠ 实现缺陷）
REASON_MISSING_CONFIG = "missing_config"
REASON_MISSING_CREDENTIAL = "missing_credential"
REASON_SERVICE_FAULT = "service_fault"
REASON_IMPL_DEFECT = "implementation_defect"
REASON_BINARY_ONLY = "binary_available_session_unverified"
REASON_CONTRACT_GAP = "contract_gap"
REASON_NETWORK_PROXY = "network_or_proxy_fault"
REASON_NOT_ATTEMPTED = "not_attempted"
REASON_EXTERNAL_BLOCKED = "external_blocked"

# 前向恢复责任（AC-04）
FORWARD_SETTLE_OWNER = "R-016 Developer"
FORWARD_SETTLE_REVIEWER = "R-016 Code Reviewer"

# 报告文件名
ENV_MATRIX_FILENAME = "r016_env_matrix.json"
INTEGRATION_REPORT_FILENAME = "r016_integration_report.json"
FORWARD_REPORT_FILENAME = "r016_forward_report.json"
UNVERIFIED_FILENAME = "r016_unverified.json"
