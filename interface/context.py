"""Menu filtré selon les droits, compteur de notifications."""
from .registre import MENU, PAR_CLE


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
            else:
                m = PAR_CLE[it]
                if not user.has_perm(m.perm("view")):
                    continue
                libelle, icone, url = m.titre, m.icone, f"/m/{m.cle}/"
            actif = chemin == url if url == "/" else chemin.startswith(url)
            liens.append({"libelle": libelle, "icone": icone, "url": url, "actif": actif})
        if liens:
            sections.append({"titre": titre, "liens": liens})
    return {"menu": sections, "nb_notifs": user.notifications.filter(lue=False).count()}
