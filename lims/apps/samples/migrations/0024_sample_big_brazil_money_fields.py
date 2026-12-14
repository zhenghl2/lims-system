from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("samples", "0023_sample_is_urgent"),
    ]

    operations = [
        migrations.AlterField(
            model_name="sample",
            name="price",
            field=models.CharField(blank=True, default="", help_text="Price (Brazil-specific)", max_length=100),
        ),
        migrations.AlterField(
            model_name="sample",
            name="balance",
            field=models.CharField(blank=True, default="", help_text="Balance (Brazil-specific)", max_length=200),
        ),
    ]
