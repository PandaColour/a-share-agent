# -*- coding: utf-8 -*-
"""周期/事件触发常量（ISS-13 默认可配置；非买卖门槛）。"""

# 配置默认（交易日）
DEFAULT_INDUSTRY_SCAN_PERIOD_DAYS = 7
DEFAULT_STOCK_TRACKING_PERIOD_DAYS = 1

# 异常量价默认阈值（可关闭）
DEFAULT_ABS_RETURN_PCT = 7.0
DEFAULT_VOLUME_RATIO = 2.0
DEFAULT_VOLUME_LOOKBACK = 20

TRIGGER_WEEKLY_INDUSTRY = "weekly_industry_scan"
TRIGGER_DAILY_TRACKING = "daily_tracking"
TRIGGER_DAILY_SETTLEMENT = "daily_forecast_settlement"
TRIGGER_EVENT_RESEARCH = "event_research"
TRIGGER_EXTRA_ANALYSIS = "extra_analysis"
TRIGGER_REVIEW = "conflict_review"

EVENT_ANNOUNCEMENT = "announcement"
EVENT_ABNORMAL_VOLUME_PRICE = "abnormal_volume_price"
EVENT_CONFLICT = "agent_conflict"

STATUS_ENQUEUED = "enqueued"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped_unchanged"
STATUS_REJECTED = "rejected"
