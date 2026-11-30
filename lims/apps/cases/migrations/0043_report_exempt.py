# -*- coding: utf-8 -*-
"""2026-11-30 报告模块「不出报告」：配对豁免字段 + 案例样本徽标字段"""
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("cases", "0042_casesample_backup_released_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="nipptbioinfopair",
            name="report_exempt",
            field=models.BooleanField(default=False, db_index=True),
        ),
        migrations.AddField(
            model_name="nipptbioinfopair",
            name="report_exempt_reason",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="nipptbioinfopair",
            name="report_exempt_by",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="+", to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="nipptbioinfopair",
            name="report_exempt_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="casesample",
            name="report_exempt",
            field=models.BooleanField(default=False, db_index=True),
        ),
        migrations.AddField(
            model_name="casesample",
            name="report_exempt_reason",
            field=models.TextField(blank=True, default=""),
        ),
    ]
