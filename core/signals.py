"""Journalisation automatique des créations, modifications et suppressions."""
from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver
from django.forms.models import model_to_dict

APPS_SUIVIES = {"core", "parc", "deplacements", "carburant", "maintenance", "evaluations", "finances"}
EXCLUS = {"JournalActivite", "Notification", "SequenceDocument", "TransactionCarte", "QuestionSecrete", "TentativeConnexion"}


def _suivi(sender):
    return sender._meta.app_label in APPS_SUIVIES and sender.__name__ not in EXCLUS


def _etat(instance):
    from django.db.models.fields.files import FieldFile

    data = model_to_dict(instance)
    etat = {}
    for k, v in data.items():
        if isinstance(v, list):
            continue
        if isinstance(v, FieldFile):
            v = v.name or None
        etat[k] = str(v) if v is not None else None
    return etat


@receiver(pre_save)
def memoriser_ancien(sender, instance, **kwargs):
    if not _suivi(sender) or not instance.pk:
        return
    ancien = sender.objects.filter(pk=instance.pk).first()
    instance._etat_avant = _etat(ancien) if ancien else None


@receiver(post_save)
def journaliser_sauvegarde(sender, instance, created, raw=False, **kwargs):
    if raw or not _suivi(sender):
        return
    from .models import JournalActivite

    apres = _etat(instance)
    if created:
        JournalActivite.ecrire("creation", instance, nouvelle=apres)
        return
    avant = getattr(instance, "_etat_avant", None) or {}
    changes = {k: v for k, v in apres.items() if avant.get(k) != v and k not in ("modifie_le",)}
    if changes:
        JournalActivite.ecrire("modification", instance, ancienne={k: avant.get(k) for k in changes}, nouvelle=changes)


@receiver(post_delete)
def journaliser_suppression(sender, instance, **kwargs):
    if not _suivi(sender):
        return
    from .models import JournalActivite

    JournalActivite.ecrire("suppression", instance, ancienne=_etat(instance))


@receiver(user_logged_in)
def journaliser_connexion(sender, request, user, **kwargs):
    from .models import JournalActivite

    JournalActivite.ecrire("connexion", utilisateur=user, module="authentification", reference=user.get_username())


from django.contrib.auth import get_user_model  # noqa: E402
from django.db.models.signals import m2m_changed  # noqa: E402


@receiver(m2m_changed, sender=get_user_model().groups.through)
def acces_logiciel_selon_role(sender, instance, action, **kwargs):
    """Un utilisateur qui reçoit un rôle peut se connecter au logiciel."""
    if action == "post_add" and not instance.is_staff:
        type(instance).objects.filter(pk=instance.pk).update(is_staff=True)
