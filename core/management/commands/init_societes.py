"""
Crée les sociétés du groupe avec leur logo (à lancer une fois) :
    python manage.py init_societes
Les coordonnées (adresse, NIF, STAT…) se complètent ensuite dans Administration → Sociétés.
"""
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand

SOCIETES = [
    ("Institut Médical de Madagascar", "IMM", "imm.png", "For Excellence in Care", "#1E3A8A"),
    ("AROVY Healthcare", "AROVY", "arovy.png", "Miahy ny ankohonana", "#C62828"),
    ("VOAHARY", "VOAHARY", "voahary.png", "", "#7CB342"),
    ("Madagascar Medical Technology", "MMT", "mmt.png", "", "#0E7490"),
]


class Command(BaseCommand):
    help = "Crée les sociétés IMM, AROVY, VOAHARY et MMT avec leur logo."

    def handle(self, *args, **opts):
        from core.models import Societe

        for nom, sigle, logo, slogan, couleur in SOCIETES:
            s, cree = Societe.objects.get_or_create(sigle=sigle, defaults={"nom": nom, "slogan": slogan, "couleur": couleur})
            if not s.logo:
                chemin = Path(settings.BASE_DIR) / "static" / "img" / "societes" / logo
                with open(chemin, "rb") as f:
                    s.logo.save(logo, File(f), save=True)
            self.stdout.write(f"{'Créée' if cree else 'Déjà présente'} : {s}")
