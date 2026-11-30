# -*- coding: utf-8 -*-
"""JSON 渲染兜底：inf / nan 一律输出 null。

背景（2026-11-30）：生信批次 20261128-06-001 的一个配对 father_het_ratio 入库成了 inf，
DRF 默认 JSONRenderer 用 allow_nan=False → 详情接口 500，前端「load fail」，整批打不开。
入库侧已加有限性校验；这里再兜一道，历史脏值也不会再拖垮整页。
"""
import math
from decimal import Decimal

from rest_framework.renderers import JSONRenderer


def _finite(v):
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, Decimal):
        return v if v.is_finite() else None
    return v


def sanitize_non_finite(obj):
    """递归把非有限数值（float inf/nan、Decimal Infinity/NaN）换成 None。"""
    if isinstance(obj, dict):
        return {k: sanitize_non_finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_non_finite(v) for v in obj]
    return _finite(obj)


class SafeJSONRenderer(JSONRenderer):
    def render(self, data, accepted_media_type=None, renderer_context=None):
        return super().render(sanitize_non_finite(data), accepted_media_type, renderer_context)
