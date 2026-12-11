"""La caisse se remplit toute seule : paiement de facture = entrée, dépense ou recharge de carte = sortie."""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import Depense, MouvementCaisse, Paiement, synchroniser_caisse


def _qui(f):
    if f.societe_cliente_id:
        return f.societe_cliente.sigle
    return str(f.client) if f.client_id else ""


@receiver(post_save, sender=Paiement)
def paiement_vers_caisse(sender, instance, **kwargs):
    f = instance.facture
    synchroniser_caisse(
        "paiement", instance, instance.statut == "valide",
        date=instance.date, sens="entree", montant=instance.montant, categorie="Paiement de facture",
        libelle=f"{instance.get_nature_display()} — facture {f.numero or ('brouillon n°' + str(f.pk))} ({instance.reference})",
        mode=instance.mode, societe=f.societe_emettrice, beneficiaire=instance.payeur or _qui(f), responsable=instance.responsable)


@receiver(post_save, sender=Depense)
def depense_vers_caisse(sender, instance, **kwargs):
    d = instance
    synchroniser_caisse(
        "depense", d, True, date=d.date, sens="sortie", montant=d.montant, categorie="Dépense",
        libelle=f"{d.categorie} — {d.vehicule.immatriculation}" + (f" ({d.fournisseur})" if d.fournisseur else ""),
        mode=d.mode_paiement, societe=d.vehicule.societe, beneficiaire=d.fournisseur, responsable=d.responsable)


def recharge_vers_caisse(sender, instance, **kwargs):
    r = instance
    montant = r.montant_valide or r.montant_propose
    synchroniser_caisse(
        "rechargement", r, r.statut == "effectuee" and bool(montant),
        date=timezone.localtime(r.modifie_le or r.cree_le).date(), sens="sortie", montant=montant,
        categorie="Recharge carte carburant", libelle=f"Recharge carte {r.carte.numero} ({r.numero})",
        societe=r.carte.societe, beneficiaire=r.carte.fournisseur, responsable=r.responsable)


for modele, source in ((Paiement, "paiement"), (Depense, "depense")):
    def _retirer(sender, instance, source=source, **kwargs):
        synchroniser_caisse(source, instance, False)
    post_delete.connect(_retirer, sender=modele, weak=False, dispatch_uid=f"caisse-retirer-{source}")


def brancher_recharges():
    from carburant.models import DemandeRechargement

    post_save.connect(recharge_vers_caisse, sender=DemandeRechargement, dispatch_uid="caisse-recharge")
    post_delete.connect(lambda sender, instance, **kw: synchroniser_caisse("rechargement", instance, False),
                        sender=DemandeRechargement, weak=False, dispatch_uid="caisse-recharge-retirer")
