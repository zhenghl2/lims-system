# -*- coding: utf-8 -*-
"""样本实验记录 → 批次深链：后端补 batch_id"""
import io

P = "/opt/lims/lims/apps/samples/qc_utils.py"
s = io.open(P, encoding="utf-8").read()

A1 = '''            "step": "PLASMA_SEPARATED", "label": STEP_LABELS["PLASMA_SEPARATED"],
            "attempt": 1, "batch": b.batch_number, "batch_status": b.status,'''
assert s.count(A1) == 1, "血浆锚点"
s = s.replace(A1, '''            "step": "PLASMA_SEPARATED", "label": STEP_LABELS["PLASMA_SEPARATED"],
            "attempt": 1, "batch": b.batch_number, "batch_id": str(b.id),
            "batch_status": b.status,''', 1)

A2 = '''                "attempt": attempt, "batch": r.batch.batch_number if r.batch else "",
                "batch_status": r.batch.status if r.batch else "",'''
assert s.count(A2) == 1, "步骤锚点"
s = s.replace(A2, '''                "attempt": attempt, "batch": r.batch.batch_number if r.batch else "",
                # 2026-12-08：批次 id 供前端跳转（号码不唯一到表，必须带 id + step 区分）
                "batch_id": str(r.batch_id) if r.batch_id else "",
                "batch_status": r.batch.status if r.batch else "",''', 1)

io.open(P, "w", encoding="utf-8").write(s)
print("后端：批次 id 已补")
