from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("learning", "0006_study_lists"),
    ]

    operations = [
        migrations.AddField(
            model_name="studymark",
            name="grade",
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=2, null=True),
        ),
    ]
