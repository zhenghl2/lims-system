import os, sys, django
sys.path[:0] = ["/app"]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "lims.config.settings.prod")
django.setup()
from lims.apps.samples.models import Sample
from lims.apps.samples.qc_utils import _step_defs
s = Sample.objects.get(sample_id="SMP-20261130-0008")
print("样本", s.sample_id, "| DB status:", s.status)
for code, M in _step_defs():
    rows = M.objects.filter(sample=s).order_by("created_at")
    for r in rows:
        print("  %-11s 批次=%-24s 行status=%-12s qc=%-10s 建行=%s 完成=%s" % (
            code, getattr(r.batch, "batch_number", "?"), r.status, r.qc_status or "-",
            r.created_at.strftime("%m-%d %H:%M"), (r.processed_at.strftime("%m-%d %H:%M") if getattr(r, "processed_at", None) else "-")))
    if not rows: print("  %-11s （无批次行）" % code)
print("\n=== 各步模型可用字段（给弹窗用）===")
for code, M in _step_defs():
    names = [f.name for f in M._meta.fields if f.name not in ("id",)]
    print(code, ":", ", ".join(names))
