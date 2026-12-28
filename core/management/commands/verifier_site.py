"""Vérifie que toutes les pages du logiciel s'ouvrent sans erreur (lecture seule, aucune donnée modifiée)."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.test import Client


class Command(BaseCommand):
    help = "Ouvre toutes les pages avec un compte administrateur et signale les erreurs."

    def handle(self, *args, **opts):
        from interface.registre import MODULES

        admin = get_user_model().objects.filter(is_superuser=True, is_active=True).first()
        if not admin:
            self.stdout.write("Aucun administrateur."); return
        hote = (settings.ALLOWED_HOSTS or ["localhost"])[0].lstrip(".")
        c = Client(HTTP_HOST=hote)
        c.force_login(admin)
        urls = ["/", "/assistant/", "/notifications/", "/caisse/", "/whatsapp/", "/plein/", "/gps-capture/", "/etat-carburant/",
                "/dossier-parc/", "/import-export/", "/utilisateurs/", "/parametres/", "/recherche/?q=a",
                "/photos/", "/planning-chauffeurs/", "/planning-chauffeurs/absence/", "/planning-chauffeurs/excel/"]
        for m in MODULES:
            urls.append(f"/m/{m.cle}/")
            if not m.lecture_seule:
                urls.append(f"/m/{m.cle}/nouveau/")
            obj = m.model.objects.order_by("-pk").first()
            if obj:
                urls.append(f"/m/{m.cle}/{obj.pk}/")
        erreurs = []
        for u in urls:
            try:
                r = c.get(u, secure=True)
                if r.status_code >= 400:
                    erreurs.append(f"{u} → {r.status_code}")
            except Exception as e:  # noqa: BLE001
                erreurs.append(f"{u} → {type(e).__name__}: {e}")
        c.logout()
        self.stdout.write(f"PAGES {len(urls)} ERREURS {len(erreurs)}")
        for e in erreurs:
            self.stdout.write(e)
