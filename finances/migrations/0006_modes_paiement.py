from django.db import migrations

MODES = ["Espèces", "MVola", "Orange Money", "Airtel Money", "Chèque", "Virement bancaire", "Carte bancaire", "Mobile Money",
         "Carte carburant", "Autres"]


def ajouter(apps, schema_editor):
    ModePaiement = apps.get_model("finances", "ModePaiement")
    for nom in MODES:
        ModePaiement.objects.get_or_create(nom=nom)
    Paiement = apps.get_model("finances", "Paiement")
    for p in Paiement.objects.select_related("facture"):
        f = p.facture
        avant = sum(x.montant for x in f.paiements.filter(statut="valide", date__lte=p.date).exclude(pk=p.pk) if x.pk < p.pk)
        if f.statut != "brouillon" and avant + p.montant >= f.total:
            p.nature = "solde" if avant > 0 else "total"
        else:
            p.nature = "avance"
        p.save(update_fields=["nature"])


def caisse(apps, schema_editor):
    from finances import signals
    from finances.models import Paiement

    for p in Paiement.objects.all():
        signals.paiement_vers_caisse(Paiement, p)


class Migration(migrations.Migration):
    dependencies = [("finances", "0005_paiement_avance")]
    operations = [migrations.RunPython(ajouter, migrations.RunPython.noop), migrations.RunPython(caisse, migrations.RunPython.noop)]
