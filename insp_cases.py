import os, sys, django
sys.path[:0] = ["/app"]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "lims.config.settings.prod")
django.setup()
from django.apps import apps
from lims.apps.cases.models import Case, CaseSample

NUMS = ["NIPPT-20260930-0004", "NIPPT-20260930-0025", "NIPPT-20261008-0026",
        "NIPPT-20261016-0015", "NIPPT-20261016-0016", "NIPPT-20261020-0030",
        "NIPPT-20261023-0012"]

# 所有指向 Case 的 FK
refs = []
for m in apps.get_models():
    if m is Case:
        continue
    for f in m._meta.get_fields():
        if getattr(f, "many_to_one", False) and getattr(getattr(f, "remote_field", None), "model", None) is Case:
            refs.append((m, f.name))
print("指向 Case 的模型:", [(m.__name__, n) for m, n in refs])

for num in NUMS:
    c = Case.objects.filter(case_number=num).first()
    if not c:
        print(num, "不存在"); continue
    info = {"case_number": c.case_number, "status": c.status, "created": str(c.created_at.date()),
            "samples": c.case_samples.count(), "refs": {}}
    for m, fn in refs:
        try:
            n = m.objects.filter(**{fn: c}).count()
        except Exception:
            continue
        if n:
            info["refs"][m.__name__ + "." + fn] = n
    print(num, "| status=", c.status, "| 样本=", info["samples"], "| 引用=", info["refs"] or "无")
