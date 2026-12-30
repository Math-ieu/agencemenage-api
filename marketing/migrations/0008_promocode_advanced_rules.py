from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('marketing', '0007_adspendentry'),
    ]

    operations = [
        migrations.AddField(
            model_name='promocode',
            name='min_passages_per_month',
            field=models.PositiveSmallIntegerField(
                blank=True,
                null=True,
                verbose_name='Minimum de passages au démarrage',
            ),
        ),
        migrations.AddField(
            model_name='promocode',
            name='preserve_on_renewal',
            field=models.BooleanField(
                default=False,
                verbose_name="Maintenir l'avantage au renouvellement",
            ),
        ),
        migrations.AddField(
            model_name='promocode',
            name='pricing_rules',
            field=models.JSONField(
                blank=True,
                default=dict,
                verbose_name='Règles tarifaires avancées (forfaits fixes, arrondi, comparatif)',
            ),
        ),
        migrations.AddField(
            model_name='promocode',
            name='version',
            field=models.PositiveIntegerField(
                default=1,
                verbose_name='Version de la règle promotionnelle',
            ),
        ),
    ]
