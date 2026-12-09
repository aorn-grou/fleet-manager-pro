"""
« Créer depuis WhatsApp » : on colle le message reçu, le logiciel en tire une demande de déplacement pré-remplie.

Rien n'est enregistré ici : le formulaire habituel s'ouvre déjà rempli, l'utilisateur vérifie puis enregistre.
Comprend le français et quelques mots malgaches courants (rahampitso, anio, olona, maika…).
"""
import datetime as dt
import re
import unicodedata

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone

CLE_SESSION = "whatsapp_demande"

JOURS = {"lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4, "samedi": 5, "dimanche": 6,
         "alatsinainy": 0, "talata": 1, "alarobia": 2, "alakamisy": 3, "zoma": 4, "asabotsy": 5, "alahady": 6}
MOIS = {"janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
        "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
        "janv": 1, "fev": 2, "avr": 4, "juil": 7, "sept": 9, "oct": 10, "nov": 11, "dec": 12}
ABREV_LIEUX = {"tana": "Antananarivo", "tnr": "Antananarivo", "tamatave": "Toamasina", "tuléar": "Toliara",
               "tulear": "Toliara", "majunga": "Mahajanga", "diego": "Antsiranana", "fianar": "Fianarantsoa"}
FLECHE = r"(?:→|->|=>|—>|–>|>>|\s-\s|\s–\s|\s—\s)"
FIN_LIEU = (r"(?=\s*(?:[,.;!?\n(]|$|\s(?:le|la|les|demain|apres|après|aujourd|ce|cet|cette|pour|avec|a|à|vers|via|en|de|du|des|"
            r"et|retour|depart|départ|\d|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|matin|soir|midi|rahampitso|anio)\b))")


def sans_accents(t):
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()


MOTS_VIDES = {"bonjour", "salut", "manao", "ahoana", "demain", "aujourd'hui", "le", "la", "les", "de", "du", "des", "depuis",
              "depart", "départ", "a", "à", "au", "vers", "pour", "ce", "matin", "soir", "midi", "rahampitso", "anio", "urgent",
              "il", "faut", "une", "un", "voiture", "course", "aller", "on", "va", "nous", "allons", "svp", "merci", "et", "puis"}


def _lieu(t):
    t = re.sub(r"\s+", " ", t).strip(" .,;:-–—'\"")
    mots = t.split(" ")
    while mots and (re.search(r"\d", mots[0]) or sans_accents(mots[0]) in {sans_accents(m) for m in MOTS_VIDES}
                    or sans_accents(mots[0]) in JOURS):
        mots.pop(0)
    t = " ".join(mots)
    if not t:
        return ""
    return ABREV_LIEUX.get(sans_accents(t), t[:1].upper() + t[1:])


def _heure(txt):
    """Première heure trouvée : 8h, 8h30, 08:30, 14 h, à 9."""
    m = re.search(r"\b([01]?\d|2[0-3])\s*(?:h|:|heures?|ora)\s*([0-5]\d)?\b", txt)
    if m:
        return int(m.group(1)), int(m.group(2) or 0)
    m = re.search(r"\b(?:a|vers)\s+([01]?\d|2[0-3])\b(?!\s*(?:personnes?|pers|passagers?|pax|olona|km|jours?|/))", txt)
    if m:
        return int(m.group(1)), 0
    if re.search(r"\bmatin|maraina\b", txt):
        return 8, 0
    if re.search(r"\bmidi|atoandro\b", txt):
        return 12, 0
    if re.search(r"\bapres[- ]midi|tolakandro\b", txt):
        return 14, 0
    if re.search(r"\bsoir|hariva\b", txt):
        return 17, 0
    return None


def _jour(txt, aujourdhui):
    """Date trouvée dans le texte (déjà sans accents), sinon None."""
    if re.search(r"\bapres[- ]demain|afaka\s+ampitso\b", txt):
        return aujourdhui + dt.timedelta(days=2)
    if re.search(r"\bdemain|rahampitso\b", txt):
        return aujourdhui + dt.timedelta(days=1)
    if re.search(r"\baujourd|\bce\s+(?:matin|soir)|\bcet\s+apres|\banio\b|\bandroany\b", txt):
        return aujourdhui
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?\b", txt)
    if m:
        j, mo, a = int(m.group(1)), int(m.group(2)), m.group(3)
        a = (int(a) + 2000 if len(a) == 2 else int(a)) if a else aujourdhui.year
        try:
            d = dt.date(a, mo, j)
            return d.replace(year=d.year + 1) if not m.group(3) and d < aujourdhui else d
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})\s+(" + "|".join(sorted(MOIS, key=len, reverse=True)) + r")\b\.?(?:\s+(\d{4}))?", txt)
    if m:
        try:
            d = dt.date(int(m.group(3) or aujourdhui.year), MOIS[m.group(2)], int(m.group(1)))
            return d.replace(year=d.year + 1) if not m.group(3) and d < aujourdhui else d
        except ValueError:
            pass
    m = re.search(r"\b(" + "|".join(JOURS) + r")\b", txt)
    if m:
        ecart = (JOURS[m.group(1)] - aujourdhui.weekday()) % 7 or 7
        return aujourdhui + dt.timedelta(days=ecart)
    return None


def _trouver(objets, texte_norm, cles):
    """Premier objet dont un des libellés (≥ 3 lettres) apparaît comme mot entier dans le message."""
    for o in objets:
        for cle in cles(o):
            c = sans_accents(str(cle or "")).strip()
            if len(c) >= 3 and re.search(r"(?<![\w])" + re.escape(c) + r"(?![\w])", texte_norm):
                return o, cle
    return None, None


def analyser(message, maintenant=None):
    """Retourne (valeurs initiales du formulaire, liste de ce qui a été compris, liste de ce qui manque)."""
    from core.models import Departement, Societe
    from finances.models import Client
    from parc.models import Chauffeur, Vehicule

    maintenant = timezone.localtime(maintenant or timezone.now())
    brut = message.strip()
    txt = sans_accents(brut)
    init, compris, manque = {}, [], []

    # Société (sigle ou nom), puis service, client externe, véhicule, chauffeur
    soc, mot = _trouver(Societe.objects.all(), txt, lambda s: [s.sigle, s.nom])
    if soc:
        init["societe"] = soc.pk
        compris.append(f"Société : {soc.sigle}")
    dep, _ = _trouver(Departement.objects.filter(actif=True), txt, lambda d: [d.nom, d.code])
    if dep:
        init["departement"] = dep.pk
        compris.append(f"Service : {dep.nom}")
    cli, _ = _trouver(Client.objects.all(), txt, lambda c: [c.nom])
    if cli:
        init["client"] = cli.pk
        compris.append(f"Client : {cli.nom}")
    veh, _ = _trouver(Vehicule.objects.exclude(statut="archive"), txt,
                      lambda v: [v.immatriculation, v.immatriculation.replace(" ", ""), v.code, f"{v.marque} {v.modele}", v.modele])
    if veh:
        init["vehicule_demande"] = veh.pk
        compris.append(f"Véhicule : {veh.immatriculation} ({veh.marque} {veh.modele})")
    ch, _ = _trouver(Chauffeur.objects.exclude(statut="archive"), txt,
                     lambda c: [f"{c.prenom} {c.nom}".strip(), f"{c.nom} {c.prenom}".strip(), c.nom])
    if ch:
        init["chauffeur"] = ch.pk
        compris.append(f"Chauffeur : {ch.nom} {ch.prenom}".strip())

    # Trajet : on travaille sur le texte d'origine (accents, majuscules) ligne à ligne
    texte = re.sub(r"[ \t]+", " ", brut)
    depart = destination = ""
    etapes_fleche = []
    chaine = re.search(r"([A-Za-zÀ-ÿ'][\wÀ-ÿ' ]{1,40}?(?:\s*(?:→|->|=>|—>|–>|>>)\s*[A-Za-zÀ-ÿ'][\wÀ-ÿ' ]{1,40}?){2,})" + FIN_LIEU, texte)
    if chaine:
        morceaux = re.split(r"\s*(?:→|->|=>|—>|–>|>>)\s*", chaine.group(1))
        etapes_fleche = [_lieu(x) for x in morceaux[1:-1] if _lieu(x)]
        texte_trajet = morceaux[0] + " → " + morceaux[-1]
    else:
        texte_trajet = texte
    m = re.search(r"([A-Za-zÀ-ÿ'][\wÀ-ÿ' ]{1,40}?)\s*" + FLECHE + r"\s*([A-Za-zÀ-ÿ'][\wÀ-ÿ' ]{1,40}?)" + FIN_LIEU, texte_trajet)
    if m:
        depart, destination = m.group(1), m.group(2)
        depart = re.split(r"\b(?:de|depuis|départ|depart|demain|aujourd'hui|ce matin|le|la)\b", depart, flags=re.I)[-1]
    else:
        m = re.search(r"\b(?:de|depuis|départ de|depart de|avy any|avy amin'ny)\s+([A-ZÀ-Ý][\wÀ-ÿ' -]{1,40}?)\s+"
                      r"(?:à|a|vers|jusqu'à|jusqu'a|pour|ho any|any)\s+([A-ZÀ-Ý][\wÀ-ÿ' -]{1,40}?)" + FIN_LIEU, texte)
        if m:
            depart, destination = m.group(1), m.group(2)
        else:
            m = re.search(r"\b(?:vers|à destination de|direction|jusqu'à|ho any|mankany|aller à|aller a|pour aller à|pour aller a)\s+"
                          r"([A-ZÀ-Ý][\wÀ-ÿ' -]{1,40}?)" + FIN_LIEU, texte, re.I)
            if m:
                destination = m.group(1)
            m2 = re.search(r"\b(?:départ|depart|depuis|avy any)\s*(?:de|:)?\s+([A-ZÀ-Ý][\wÀ-ÿ' -]{1,40}?)" + FIN_LIEU, texte)
            if m2:
                depart = m2.group(1)
    depart, destination = _lieu(depart), _lieu(destination)
    if soc and sans_accents(destination) in (sans_accents(soc.sigle), sans_accents(soc.nom)):
        destination = ""
    if depart:
        init["lieu_depart"] = depart
        compris.append(f"Départ : {depart}")
    else:
        manque.append("le lieu de départ")
    if destination:
        init["destination"] = destination
        compris.append(f"Destination : {destination}")
    else:
        manque.append("la destination")
    if etapes_fleche:
        init["etapes"] = "\n".join(etapes_fleche)
        compris.append("Étapes : " + ", ".join(etapes_fleche))
    m = None if etapes_fleche else re.search(r"\b(?:en passant par|via|par)\s+([A-ZÀ-Ý][\wÀ-ÿ' ,-]{1,80}?)" + FIN_LIEU, texte)
    if m:
        etapes = [_lieu(e) for e in re.split(r",| et ", m.group(1)) if _lieu(e)]
        if etapes:
            init["etapes"] = "\n".join(etapes)
            compris.append("Étapes : " + ", ".join(etapes))

    # Date et heure de départ, puis retour
    partie_retour = ""
    mr = re.search(r"\b(?:retour|miverina|retourner|rentrer)\b(.*)", txt, re.S)
    partie_aller = txt[:mr.start()] if mr else txt
    if mr:
        partie_retour = mr.group(1)[:80]
    jour = _jour(partie_aller, maintenant.date())
    heure = _heure(partie_aller)
    urgent = bool(re.search(r"\b(?:urgent|urgence|tres vite|au plus vite|asap|maika|maikatra|vonjy taitra)\b", txt))
    if not (jour or heure) and urgent:
        tout_de_suite = (maintenant + dt.timedelta(minutes=15)).replace(second=0, microsecond=0)
        jour, heure = tout_de_suite.date(), (tout_de_suite.hour, tout_de_suite.minute - tout_de_suite.minute % 5)
    if jour or heure:
        jour = jour or (maintenant.date() if heure and (heure[0], heure[1]) > (maintenant.hour, maintenant.minute)
                        else maintenant.date() + dt.timedelta(days=1))
        h, mi = heure or (8, 0)
        dep_dt = dt.datetime.combine(jour, dt.time(h, mi))
        compris.append(f"Départ prévu : {dep_dt:%d/%m/%Y à %Hh%M}" + ("" if heure else " (heure non précisée : 8h00 proposé)"))
    else:
        dep_dt = None
        manque.append("la date et l'heure de départ")
    ret_dt = None
    if dep_dt:
        jr, hr = _jour(partie_retour, dep_dt.date()) if partie_retour else None, _heure(partie_retour) if partie_retour else None
        nb_j = re.search(r"\b(\d+)\s*(?:jours?|andro)\b", partie_aller)
        if jr or hr:
            ret_dt = dt.datetime.combine(jr or dep_dt.date(), dt.time(*(hr or (17, 0))))
            if ret_dt <= dep_dt:
                ret_dt += dt.timedelta(days=1)
            compris.append(f"Retour prévu : {ret_dt:%d/%m/%Y à %Hh%M}")
        elif nb_j:
            ret_dt = dt.datetime.combine(dep_dt.date() + dt.timedelta(days=int(nb_j.group(1))), dt.time(17, 0))
            compris.append(f"Retour prévu : {ret_dt:%d/%m/%Y à %Hh%M} ({nb_j.group(1)} jours)")
        else:
            ret_dt = dep_dt.replace(hour=18, minute=0) if dep_dt.hour < 16 else dep_dt + dt.timedelta(hours=3)
            compris.append(f"Retour prévu : {ret_dt:%d/%m/%Y à %Hh%M} (non précisé : à vérifier)")
        init["depart_prevu"] = dep_dt.strftime("%Y-%m-%dT%H:%M")
        init["retour_prevu"] = ret_dt.strftime("%Y-%m-%dT%H:%M")

    # Passagers et urgence
    m = re.search(r"\b(\d{1,2})\s*(?:personnes?|pers\b|passagers?|pax|olona|places?)", txt) or \
        re.search(r"\b(?:olona|passagers?|personnes?)\s*:?\s*(\d{1,2})\b", txt) or \
        re.search(r"\b(?:nous sommes|on est|nombre\s*:?)\s*(\d{1,2})\b", txt)
    if m:
        init["nb_passagers"] = int(m.group(1))
        compris.append(f"Passagers : {m.group(1)}")
    elif re.search(r"\b(?:seul|tout seul|irery)\b", txt):
        init["nb_passagers"] = 1
        compris.append("Passagers : 1")
    if urgent:
        init["type_course"] = "urgence"
        compris.append("Type : Urgence")
    elif re.search(r"\b(?:tous les jours|chaque jour|quotidien|isan'andro)\b", txt):
        init["type_course"] = "quotidienne"
        compris.append("Type : Course quotidienne")

    init["motif"] = brut[:2000]
    init["observations"] = f"Créée depuis un message WhatsApp le {maintenant:%d/%m/%Y à %Hh%M}."
    return init, compris, manque


@login_required
def creer_demande(request):
    if not request.user.has_perm("deplacements.add_demandedeplacement"):
        raise PermissionDenied
    message = ""
    if request.method == "POST":
        message = request.POST.get("message", "").strip()
        expediteur = request.POST.get("expediteur", "").strip()
        if not message:
            messages.error(request, "Collez d'abord le message WhatsApp dans la grande case.")
        else:
            init, compris, manque = analyser(message)
            if expediteur:
                init["observations"] += f" Envoyé par : {expediteur}."
            request.session[CLE_SESSION] = init
            if compris:
                messages.success(request, "Compris dans le message : " + " · ".join(compris))
            if manque:
                messages.warning(request, "Pas trouvé dans le message, à compléter : " + ", ".join(manque) + ".")
            messages.info(request, "Vérifiez la demande puis cliquez sur « Enregistrer ». Rien n'est enregistré tant que vous ne validez pas.")
            return redirect("/m/demandes/nouveau/?whatsapp=1")
    return render(request, "interface/whatsapp.html", {"message": message, "titre_page": "Créer depuis WhatsApp"})
