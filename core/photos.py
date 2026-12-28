"""Compression des photos et suivi de la place qu'elles prennent sur le serveur."""
import io
import os

from django.conf import settings
from django.core.files.base import ContentFile

COTE_MAX = 1600          # pixels : largement suffisant pour voir une pièce, une rayure ou un ticket
QUALITE = 70             # JPEG
LIMITE_DEFAUT_MO = 150   # au-delà : alarme et évacuation conseillée
SEUIL_ALERTE = 0.8       # alarme à 80 % de la limite


def compresser(fichier, nom="photo"):
    """Retourne un ContentFile JPEG réduit (côté max 1600 px, qualité 70). Lève ValueError si ce n'est pas une image."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        fichier.seek(0)
        img = Image.open(fichier)
        img = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError("Ce fichier n'est pas une image lisible.") from e
    if img.mode not in ("RGB", "L"):
        fond = Image.new("RGB", img.size, "white")
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            fond.paste(img, mask=img.split()[-1])
        else:
            fond.paste(img.convert("RGB"))
        img = fond
    img.thumbnail((COTE_MAX, COTE_MAX), Image.LANCZOS)
    sortie = io.BytesIO()
    img.save(sortie, "JPEG", quality=QUALITE, optimize=True, progressive=True)
    base = os.path.splitext(os.path.basename(nom))[0][:60] or "photo"
    return ContentFile(sortie.getvalue(), name=f"{base}.jpg")


def limite_octets():
    from core.models import Parametre

    try:
        mo = float(Parametre.get("photos_limite_mo", LIMITE_DEFAUT_MO))
    except (TypeError, ValueError):
        mo = LIMITE_DEFAUT_MO
    return int(mo * 1024 * 1024)


def _taille_dossier(chemin):
    total = 0
    for racine, _dirs, fichiers in os.walk(chemin):
        for f in fichiers:
            try:
                total += os.path.getsize(os.path.join(racine, f))
            except OSError:
                pass
    return total


def occupation():
    """Place prise par les photos (entretiens + tickets de carburant) par rapport à la limite."""
    racine = settings.MEDIA_ROOT
    entretiens = _taille_dossier(os.path.join(racine, "entretiens"))
    tickets = _taille_dossier(os.path.join(racine, "carburant"))
    total = entretiens + tickets
    limite = limite_octets()
    return {"entretiens": entretiens, "tickets": tickets, "total": total, "limite": limite,
            "pct": round(total * 100 / limite) if limite else 0, "alerte": limite and total >= limite * SEUIL_ALERTE,
            "total_mo": round(total / 1048576, 1), "limite_mo": round(limite / 1048576)}


def verifier_alarme():
    """Déclenche l'alarme (cloche) chez les administrateurs quand les photos approchent de la limite."""
    from django.contrib.auth.models import User
    from django.db.models import Q
    from django.utils import timezone

    from core.models import Notification

    o = occupation()
    if not o["alerte"]:
        return o
    admins = User.objects.filter(Q(is_superuser=True) | Q(groups__name="Administrateur"), is_active=True).distinct()
    Notification.envoyer(admins, f"Photos : {o['pct']} % de la place utilisée ({o['total_mo']} Mo sur {o['limite_mo']} Mo)",
                         "Exportez les photos sur un disque dur, une clé USB ou un téléphone, puis libérez la place.",
                         priorite="urgent" if o["pct"] >= 100 else "attention", lien="/photos/",
                         cle=f"photos-pleines-{timezone.localdate():%Y%m%d}", categorie="photos")
    return o
