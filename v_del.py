import os, sys, django
sys.path[:0] = ["/app"]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "lims.config.settings.prod")
django.setup()
from lims.apps.samples.models import Sample
from lims.apps.cases.models import Case, CaseSample
gone = ["NIPPT-20260920-0009-AF1-1", "NIPPT-20261028-0021-M", "NIPPT-20260930-0004-M"]
keep = ["NIPPT-20261026-0039-M", "NIPPT-20261016-0007-RESAMPLE-1", "PT72093H", "PT72267H"]
print("应已删除:", [(g, Sample.objects.filter(sample_id=g).exists()) for g in gone])
print("应保留:", [(k, Sample.objects.filter(sample_id=k).exists()) for k in keep])
# 案例状态
for cn in ["NIPPT-20260930-0004", "NIPPT-20261020-0030"]:
    c = Case.objects.filter(case_number=cn).first()
    print(cn, "| status=", c.status, "| 样本数=", c.case_samples.count())
# 签收模块（列表接口）不再返回
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
u = get_user_model().objects.filter(is_superuser=True).first()
cl = APIClient(); cl.force_authenticate(user=u); cl.defaults["HTTP_HOST"] = "123.56.45.184"
r = cl.get("/api/v1/cases/?page_size=200&search=20260920-0009")
d = r.json()
print("API 搜索 20260920-0009:", r.status_code, "| 命中案例:", len(d.get("results", d if isinstance(d, list) else [])))
