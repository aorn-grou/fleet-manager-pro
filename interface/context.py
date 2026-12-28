"""Menu filtré selon les droits, compteur de notifications."""
from .registre import MENU, PAR_CLE

# Couleur de chaque catégorie du menu
COULEURS = {"Vue générale": "#60A5FA", "Gestion du parc": "#818CF8", "Déplacements": "#22D3EE", "Carburant": "#34D399",
            "Maintenance": "#FBBF24", "Finances": "#F472B6", "Administration": "#A78BFA"}


def interface(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or request.path.startswith(("/admin", "/static")):
        return {}
    chemin = request.path
    sections = []
    for titre, items in MENU:
        liens = []
        for it in items:
            if isinstance(it, tuple):
                libelle, icone, url = it
                url = url[4:]
                if url == "/utilisateurs/" and not user.has_perm("auth.change_user"):
                    continue
                if url == "/parametres/" and not user.has_perm("core.change_entreprise"):
                    continue
                if url == "/caisse/" and not (user.has_perm("finances.view_paiement") or user.has_perm("finances.view_depense")):
                    continue
                if url == "/planning-chauffeurs/" and not user.has_perm("parc.view_chauffeur"):
                    continue
                if url in ("/photos/", ) and not user.has_perm("maintenance.change_entretien"):
                    continue
                if url == "/gps-capture/" and not user.has_perm("parc.change_vehicule"):
                    continue
                if url == "/whatsapp/" and not user.has_perm("deplacements.add_demandedeplacement"):
                    continue
                if url == "/dossier-parc/" and not user.has_perm("parc.view_vehicule"):
                    continue
                if url == "/etat-carburant/" and not user.has_perm("carburant.view_cartecarburant"):
                    continue
            else:
                m = PAR_CLE[it]
                if not user.has_perm(m.perm("view")):
                    continue
                libelle, icone, url = m.titre, m.icone, f"/m/{m.cle}/"
            actif = chemin == url if url == "/" else chemin.startswith(url)
            liens.append({"libelle": libelle, "icone": icone, "url": url, "actif": actif})
        if liens:
            sections.append({"titre": titre, "liens": liens, "couleur": COULEURS.get(titre, "#60A5FA")})
    return {"menu": sections, "nb_notifs": user.notifications.filter(lue=False).count()}
