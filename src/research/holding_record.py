"""Recognize saved selection prose without treating missing-value labels as reasons."""


def saved_selection_reason(value):
    if not isinstance(value, str):
        return None
    reason = value.strip()
    placeholders = {'来自现有股票池，未提供大盘选股理由', '资料不足', '未知', '未提供'}
    return reason if reason and reason not in placeholders else None
