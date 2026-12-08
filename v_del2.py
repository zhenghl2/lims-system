import os, sys, django
sys.path[:0] = ["/app"]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "lims.config.settings.prod")
django.setup()
from lims.apps.cases.models import CaseSample
for t in ["PT72093H", "PT72079W_R1", "PT72267H", "PT72385W_R1"]:
    cs = CaseSample.objects.select_related("sample", "case").filter(test_sample_id=t).first()
    print("%-14s 存在=%s %s" % (t, bool(cs), (cs.case.case_number + " / " + cs.sample.sample_id) if cs else ""))
