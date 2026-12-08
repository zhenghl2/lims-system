import os, sys, django, json
sys.path[:0] = ["/app"]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "lims.config.settings.prod")
django.setup()
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from lims.apps.nipt_workflow.models import NiptBioinformaticsSample
from lims.apps.samples.models import Sample

u = get_user_model().objects.filter(is_superuser=True).first()
c = APIClient(); c.force_authenticate(user=u); c.defaults["HTTP_HOST"] = "123.56.45.184"

row = NiptBioinformaticsSample.objects.select_related("sample").order_by("-created_at").first()
s = row.sample
print("样本:", s.sample_id, "| status:", s.status)
r = c.get("/api/v1/samples/%s/experiment-timeline/" % s.id)
d = r.json()
print("接口:", r.status_code, "| steps:", len(d.get("steps", [])))
for st in d.get("steps", []):
    print("  %-14s batch=%-24s id=%-38s qc=%s" % (
        st["label"], st.get("batch") or "-", st.get("batch_id") or "无", st.get("qc_status") or "-"))
# 校验 batch_id 真能取到详情
if d.get("steps"):
    import requests
    det = c.get("/api/v1/nipt/bioinformatics/%s/" % d["steps"][-1]["batch_id"])
    print("用 batch_id 拉生信批次详情:", det.status_code, "|", det.json().get("batch_number"))
