from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("backup_manager", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="backup",
            name="progresso_percentual",
            field=models.PositiveSmallIntegerField(
                default=0,
                verbose_name="Progresso (%)",
            ),
        ),
        migrations.AddField(
            model_name="backup",
            name="etapa_atual",
            field=models.CharField(
                blank=True,
                default="",
                max_length=120,
                verbose_name="Etapa atual",
            ),
        ),
    ]
