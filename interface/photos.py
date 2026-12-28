"""Photos des entretiens/réparations : ajout compressé, export (ZIP) vers disque dur / clé USB / téléphone,
import, et évacuation pour libérer la place sur le serveur."""
import csv
import io
import os
import re
import tempfile
import zipfile

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from carburant.models import Ravitaillement
from core.photos import compresser, occupation, verifier_alarme
from maintenance.models import Entretien, PhotoEntretien

MAX_PHOTOS_ENVOI = 30


def _droit(request, perm="maintenance.change_entretien"):
    if not request.user.has_perm(perm):
        raise PermissionDenied


@login_required
@require_POST
def ajouter(request, pk):
    _droit(request)
    e = get_object_or_404(Entretien, pk=pk)
    fichiers = request.FILES.getlist("photos")[:MAX_PHOTOS_ENVOI]
    legende = request.POST.get("legende", "").strip()[:150]
    faites, refus, avant, apres = 0, [], 0, 0
    for f in fichiers:
        try:
            contenu = compresser(f, f.name)
        except ValueError:
            refus.append(f.name)
            continue
        avant += f.size
        ph = PhotoEntretien(entretien=e, legende=legende, ajoutee_par=request.user, taille=contenu.size)
        ph.image.save(contenu.name, contenu, save=True)
        apres += contenu.size
        faites += 1
    if faites:
        gain = f" (compressées : {avant / 1048576:.1f} Mo → {apres / 1048576:.1f} Mo)" if avant > apres else ""
        messages.success(request, f"{faites} photo{'s' if faites > 1 else ''} ajoutée{'s' if faites > 1 else ''}{gain}.")
    if refus:
        messages.error(request, "Fichier(s) refusé(s), ce ne sont pas des images : " + ", ".join(refus))
    o = verifier_alarme()
    if o["alerte"]:
        messages.warning(request, f"Attention : les photos prennent {o['pct']} % de la place prévue. "
                                  "Pensez à les exporter puis à libérer la place (menu Photos : exporter et libérer).")
    return redirect(f"/m/entretiens/{e.pk}/#photos")


@login_required
@require_POST
def supprimer(request, pk):
    _droit(request)
    ph = get_object_or_404(PhotoEntretien, pk=pk)
    e = ph.entretien_id
    ph.delete()
    messages.success(request, "Photo supprimée.")
    return redirect(f"/m/entretiens/{e}/#photos")


def _nom(texte):
    return re.sub(r"[^0-9A-Za-z_-]+", "-", str(texte or "")).strip("-")[:40] or "sans-nom"


@login_required
def page(request):
    _droit(request)
    o = occupation()
    ctx = {
        "o": o,
        "nb_photos": PhotoEntretien.objects.count(),
        "nb_exportees": PhotoEntretien.objects.exclude(exportee_le=None).count(),
        "nb_tickets": Ravitaillement.objects.exclude(justificatif="").count(),
        "nb_tickets_exportes": Ravitaillement.objects.exclude(justificatif="").exclude(ticket_exporte_le=None).count(),
        "aujourdhui": timezone.localdate(),
    }
    return render(request, "interface/photos.html", ctx)


@login_required
@require_POST
def exporter(request):
    """ZIP de toutes les photos (ou seulement les nouvelles) avec un fichier liste.csv pour pouvoir les réimporter."""
    _droit(request)
    nouvelles = request.POST.get("seulement") == "nouvelles"
    avec_tickets = request.POST.get("tickets") == "on"
    photos = PhotoEntretien.objects.select_related("entretien__vehicule", "entretien__type_entretien")
    tickets = Ravitaillement.objects.exclude(justificatif="").select_related("vehicule") if avec_tickets else Ravitaillement.objects.none()
    if nouvelles:
        photos, tickets = photos.filter(exportee_le=None), tickets.filter(ticket_exporte_le=None)
    if not photos.exists() and not tickets.exists():
        messages.info(request, "Aucune photo à exporter.")
        return redirect("photos")
    tmp = tempfile.TemporaryFile()
    liste = io.StringIO()
    w = csv.writer(liste, delimiter=";")
    w.writerow(["type", "id", "entretien", "ravitaillement", "vehicule", "date", "legende", "fichier"])
    ids_p, ids_t = [], []
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:  # déjà compressées en JPEG
        for ph in photos:
            e = ph.entretien
            chemin = (f"Entretiens/{_nom(e.vehicule.immatriculation)}/{e.date:%Y-%m-%d}_ENT-{e.pk}_{_nom(e.type_entretien)}/"
                      f"photo-{ph.pk}.jpg")
            try:
                z.write(ph.image.path, chemin)
            except (OSError, ValueError):
                continue
            w.writerow(["entretien", ph.pk, e.pk, "", e.vehicule.immatriculation, f"{e.date:%Y-%m-%d}", ph.legende, chemin])
            ids_p.append(ph.pk)
        for r in tickets:
            chemin = f"Tickets carburant/{_nom(r.vehicule.immatriculation)}/{timezone.localtime(r.date):%Y-%m-%d}_{_nom(r.numero)}.jpg"
            try:
                z.write(r.justificatif.path, chemin)
            except (OSError, ValueError):
                continue
            w.writerow(["ticket", r.pk, "", r.numero, r.vehicule.immatriculation, f"{timezone.localtime(r.date):%Y-%m-%d}", "", chemin])
            ids_t.append(r.pk)
        z.writestr("liste.csv", "\ufeff" + liste.getvalue())
        z.writestr("LISEZ-MOI.txt", "Photos exportées de Fleet Manager Pro.\r\nGardez ce fichier ZIP tel quel : il peut être "
                                    "réimporté dans le logiciel (menu Photos : exporter et libérer > Importer).\r\n")
    maintenant = timezone.now()
    PhotoEntretien.objects.filter(pk__in=ids_p).update(exportee_le=maintenant)
    Ravitaillement.objects.filter(pk__in=ids_t).update(ticket_exporte_le=maintenant)
    tmp.seek(0)
    nom = f"photos-fleet-{timezone.localtime():%Y-%m-%d_%Hh%M}.zip"
    return FileResponse(tmp, as_attachment=True, filename=nom, content_type="application/zip")


@login_required
@require_POST
def liberer(request):
    """Évacuation : supprime du serveur les photos déjà exportées (elles restent dans le ZIP enregistré)."""
    _droit(request)
    if request.POST.get("confirme") != "on":
        messages.error(request, "Cochez d'abord la case qui confirme que le fichier ZIP est bien enregistré sur votre disque, "
                                "votre clé USB ou votre téléphone.")
        return redirect("photos")
    avant = occupation()["total"]
    n = 0
    for ph in PhotoEntretien.objects.exclude(exportee_le=None):
        ph.delete()
        n += 1
    t = 0
    for r in Ravitaillement.objects.exclude(justificatif="").exclude(ticket_exporte_le=None):
        r.justificatif.delete(save=False)
        Ravitaillement.objects.filter(pk=r.pk).update(justificatif="")
        t += 1
    gagne = (avant - occupation()["total"]) / 1048576
    if n or t:
        messages.success(request, f"Place libérée : {n} photo(s) d'entretien et {t} ticket(s) retirés du serveur "
                                  f"({gagne:.1f} Mo). Ils restent dans votre fichier ZIP.")
    else:
        messages.info(request, "Rien à libérer : exportez d'abord les photos.")
    return redirect("photos")


@login_required
@require_POST
def importer(request):
    """Remet dans le logiciel les photos d'un ZIP exporté avant (celles qui n'y sont plus)."""
    _droit(request)
    f = request.FILES.get("zip")
    if not f:
        messages.error(request, "Choisissez le fichier ZIP exporté depuis le logiciel.")
        return redirect("photos")
    try:
        z = zipfile.ZipFile(f)
        lignes = list(csv.DictReader(io.StringIO(z.read("liste.csv").decode("utf-8-sig")), delimiter=";"))
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError):
        messages.error(request, "Ce fichier n'est pas un ZIP de photos exporté par Fleet Manager Pro (liste.csv manquant).")
        return redirect("photos")
    remises = deja = ignorees = 0
    for l in lignes:
        try:
            donnees = z.read(l["fichier"])
        except KeyError:
            ignorees += 1
            continue
        if l["type"] == "entretien":
            e = Entretien.objects.filter(pk=l["entretien"]).first() if str(l.get("entretien", "")).isdigit() else None
            if not e:
                ignorees += 1
                continue
            nom = os.path.basename(l["fichier"])
            if PhotoEntretien.objects.filter(entretien=e, image__endswith=nom).exists():
                deja += 1
                continue
            ph = PhotoEntretien(entretien=e, legende=l.get("legende", "")[:150], ajoutee_par=request.user,
                                taille=len(donnees), exportee_le=timezone.now())
            ph.image.save(nom, ContentFile(donnees), save=True)
            remises += 1
        elif l["type"] == "ticket":
            r = Ravitaillement.objects.filter(numero=l.get("ravitaillement")).first()
            if not r:
                ignorees += 1
                continue
            if r.justificatif:
                deja += 1
                continue
            r.justificatif.save(os.path.basename(l["fichier"]), ContentFile(donnees), save=False)
            Ravitaillement.objects.filter(pk=r.pk).update(justificatif=r.justificatif.name, ticket_exporte_le=timezone.now())
            remises += 1
    messages.success(request, f"Import terminé : {remises} photo(s) remise(s) dans le logiciel, {deja} déjà présente(s), "
                              f"{ignorees} ignorée(s).")
    verifier_alarme()
    return redirect("photos")


@login_required
def fichier(request, chemin):
    """Sert les fichiers envoyés (photos, tickets, justificatifs) aux seuls utilisateurs connectés."""
    from django.conf import settings
    from django.http import Http404
    from django.utils._os import safe_join

    try:
        complet = safe_join(settings.MEDIA_ROOT, chemin)
    except Exception:  # noqa: BLE001  (chemin hors du dossier)
        raise Http404
    if not os.path.isfile(complet):
        raise Http404
    rep = FileResponse(open(complet, "rb"))
    rep["Cache-Control"] = "private, max-age=86400"
    return rep
