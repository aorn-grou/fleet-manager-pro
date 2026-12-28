"""Remet le logiciel à zéro (V0) : sauvegarde d'abord, puis efface toutes les données, comptes compris.

Usage :  python manage.py remise_a_zero --confirmer EFFACER-TOUT
Ensuite, la première visite du site affiche la page « Installation » pour créer le nouvel administrateur.
"""
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone


class Command(BaseCommand):
    help = "Sauvegarde puis efface toutes les données (véhicules, chauffeurs, factures, comptes…)."

    def add_arguments(self, parser):
        parser.add_argument("--confirmer", default="", help="Écrire EFFACER-TOUT pour confirmer.")

    def handle(self, *args, **opts):
        if opts["confirmer"] != "EFFACER-TOUT":
            raise CommandError("Rien n'a été effacé. Pour confirmer : --confirmer EFFACER-TOUT")
        base = Path(settings.DATABASES["default"]["NAME"])
        if settings.DATABASES["default"]["ENGINE"] != "django.db.backends.sqlite3" or not base.exists():
            raise CommandError("Base SQLite introuvable : rien n'a été effacé.")
        dossier = Path.home() / "sauvegardes" / f"avant-remise-a-zero-{timezone.localtime():%Y-%m-%d_%Hh%M}"
        dossier.mkdir(parents=True, exist_ok=True)
        connections.close_all()
        shutil.copy2(base, dossier / base.name)
        media = Path(settings.MEDIA_ROOT)
        if media.exists() and any(media.iterdir()):
            shutil.make_archive(str(dossier / "documents"), "zip", media)
        self.stdout.write(f"Sauvegarde faite : {dossier}")
        base.unlink()
        for f in base.parent.glob(base.name + "-*"):   # fichiers -wal / -shm éventuels
            f.unlink()
        if media.exists():
            shutil.rmtree(media)
        media.mkdir(parents=True, exist_ok=True)
        call_command("migrate", verbosity=0)
        call_command("init_fleet", verbosity=0)
        call_command("init_societes", verbosity=0)
        self.stdout.write(self.style.SUCCESS(
            "REMISE A ZERO TERMINEE. Ouvrez le site : la page « Installation » permet de créer le nouvel administrateur."))
