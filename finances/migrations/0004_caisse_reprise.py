from django.db import migrations


def reprendre(apps, schema_editor):
    """Met dans la caisse les paiements, dépenses et recharges déjà enregistrés, et le solde de départ éventuel."""
    import datetime as dt
    from decimal import Decimal

    from carburant.models import DemandeRechargement
    from core.models import Parametre
    from finances import signals
    from finances.models import Depense, MouvementCaisse, Paiement

    with schema_editor.connection.cursor() as c:
        colonnes = [x.name for x in schema_editor.connection.introspection.get_table_description(c, "finances_paiement")]
    if "nature" in colonnes:  # sinon : repris par la migration 0006
        for p in Paiement.objects.all():
            signals.paiement_vers_caisse(Paiement, p)
    for d in Depense.objects.all():
        signals.depense_vers_caisse(Depense, d)
    for r in DemandeRechargement.objects.filter(statut="effectuee"):
        signals.recharge_vers_caisse(DemandeRechargement, r)
    p = Parametre.objects.filter(cle="caisse_solde_initial").first()
    if p and p.valeur and Decimal(str(p.valeur)) > 0:
        premier = MouvementCaisse.objects.order_by("date").values_list("date", flat=True).first() or dt.date.today()
        MouvementCaisse.objects.create(date=premier, sens="entree", montant=Decimal(str(p.valeur)), categorie="Solde d'ouverture",
                                       libelle="Solde d'ouverture de la caisse")


class Migration(migrations.Migration):
    dependencies = [("finances", "0003_caisse"), ("carburant", "0005_import_terrain"), ("core", "0005_journal_export"),
                    ("parc", "0006_chauffeur_fonction"), ("maintenance", "0002_libelle_curatif"), ("deplacements", "0005_tarif_demande")]
    operations = [migrations.RunPython(reprendre, migrations.RunPython.noop)]
