from django.db import migrations


def corriger(apps, schema_editor):
    """Déplacements enregistrés à 0 Ar alors que la demande avait un tarif : on recalcule, et la facture brouillon suit."""
    from deplacements.models import Deplacement

    for dep in Deplacement.objects.filter(tarif_km_applique=0, demande__tarif_km__gt=0).select_related("demande"):
        dep.save()
        d = dep.demande
        if dep.cout is not None and d.factures.filter(statut="brouillon").exists() and not d.factures.exclude(
                statut__in=["brouillon", "annulee"]).exists():
            try:
                from interface.actions import facturer_course

                facturer_course(d, None)
            except Exception:
                pass


class Migration(migrations.Migration):
    dependencies = [("deplacements", "0004_terrain"), ("finances", "0002_societes")]
    operations = [migrations.RunPython(corriger, migrations.RunPython.noop)]
