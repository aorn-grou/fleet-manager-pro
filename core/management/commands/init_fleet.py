"""
Initialise les rôles, permissions et listes de référence (sans aucune donnée fictive).
Peut être relancée sans risque : rien n'est dupliqué ni écrasé.
    python manage.py init_fleet
"""
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

TOUTES = ["view", "add", "change", "delete"]

# rôle -> {app: actions} ou {"app.modele": actions}
ROLES = {
    "Administrateur": {app: TOUTES for app in ["core", "parc", "deplacements", "carburant", "maintenance", "evaluations", "finances", "auth"]},
    "Gestionnaire du parc": {
        "parc": TOUTES, "deplacements": TOUTES, "maintenance": TOUTES, "evaluations": ["view", "add", "change"],
        "carburant": ["view", "add", "change"], "core.document": TOUTES, "core.notification": ["view", "change"],
        "core.propositionautomatique": ["view", "change"], "core.departement": ["view"],
        "finances.depense": ["view", "add"],
    },
    "Demandeur": {"deplacements.demandedeplacement": ["view", "add", "change"], "deplacements.passager": TOUTES,
                  "core.notification": ["view", "change"]},
    "Responsable financier": {
        "finances": TOUTES, "carburant.demanderechargement": TOUTES, "carburant.cartecarburant": ["view"],
        "carburant.transactioncarte": ["view"], "carburant.ravitaillement": ["view"], "parc.vehicule": ["view"],
        "deplacements.deplacement": ["view"], "core.notification": ["view", "change"], "core.propositionautomatique": ["view", "change"],
    },
    "Chauffeur": {"parc.vehicule": ["view"], "deplacements.deplacement": ["view", "add", "change"],
                  "carburant.ravitaillement": ["view", "add"], "maintenance.incident": ["view", "add"],
                  "evaluations.evaluation": ["view"], "core.notification": ["view", "change"]},
    "Évaluateur": {"evaluations": ["view", "add", "change"], "parc.chauffeur": ["view"], "parc.vehicule": ["view"],
                   "deplacements.deplacement": ["view"], "maintenance.incident": ["view"]},
}
PERMS_SPECIALES = {
    "Administrateur": ["evaluations.valider_evaluation", "finances.valider_facture", "finances.annuler_facture",
                       "carburant.approuver_demanderechargement", "deplacements.approuver_demandedeplacement"],
    "Responsable financier": ["finances.valider_facture", "finances.annuler_facture", "carburant.approuver_demanderechargement"],
    "Évaluateur": ["evaluations.valider_evaluation"],
    "Gestionnaire du parc": ["evaluations.valider_evaluation", "deplacements.approuver_demandedeplacement"],
}

REFERENCES = {
    ("parc", "CategoriePermis", "code"): ["A", "B", "C", "D", "E"],
    ("parc", "TypeCarburant", "nom"): ["Gasoil", "Essence", "Hybride", "Électrique"],
    ("finances", "ModePaiement", "nom"): ["Espèces", "MVola", "Orange Money", "Airtel Money", "Chèque", "Virement bancaire",
                                         "Carte bancaire", "Mobile Money", "Carte carburant", "Autres"],
    ("finances", "CategorieDepense", "nom"): ["Carburant", "Entretien", "Réparation", "Assurance", "Visite technique",
                                             "Pneumatiques", "Pièces détachées", "Péage", "Parking", "Autres frais"],
    ("maintenance", "TypeEntretien", "nom"): ["Vidange", "Filtres", "Pneumatiques", "Freinage", "Batterie", "Distribution",
                                             "Révision générale", "Climatisation", "Réparation mécanique", "Réparation électrique"],
}
CRITERES = ["Ponctualité", "Respect des consignes", "Respect du Code de la route", "Qualité de conduite",
            "Sécurité des passagers", "Gestion du carburant", "Entretien du véhicule", "Propreté du véhicule",
            "Respect des itinéraires", "Comportement professionnel", "Qualité du service rendu", "Communication",
            "Respect des procédures"]
BAREMES = [("Excellent", 90), ("Très bien", 80), ("Bien", 70), ("Satisfaisant", 60), ("À améliorer", 40), ("Insuffisant", 0)]


class Command(BaseCommand):
    help = "Crée les rôles, permissions et listes de référence de Fleet Manager Pro."

    def handle(self, *args, **opts):
        from django.apps import apps

        for role, regles in ROLES.items():
            groupe, cree = Group.objects.get_or_create(name=role)
            perms = []
            for cible, actions in regles.items():
                if "." in cible:
                    app, modele = cible.split(".")
                    qs = Permission.objects.filter(content_type__app_label=app, content_type__model=modele)
                else:
                    qs = Permission.objects.filter(content_type__app_label=cible)
                perms += [p for p in qs if p.codename.split("_")[0] in actions]
            for code in PERMS_SPECIALES.get(role, []):
                app, codename = code.split(".")
                perms += list(Permission.objects.filter(content_type__app_label=app, codename=codename))
            groupe.permissions.add(*perms)
            if opts["verbosity"]:
                self.stdout.write(f"Rôle « {role} » : {groupe.permissions.count()} permissions")

        for (app, modele, champ), valeurs in REFERENCES.items():
            Model = apps.get_model(app, modele)
            for v in valeurs:
                Model.objects.get_or_create(**{champ: v})
        Critere = apps.get_model("evaluations", "CritereEvaluation")
        for i, nom in enumerate(CRITERES, 1):
            Critere.objects.get_or_create(nom=nom, defaults={"ordre": i})
        Bareme = apps.get_model("evaluations", "BaremeAppreciation")
        for libelle, mini in BAREMES:
            Bareme.objects.get_or_create(note_min=mini, defaults={"libelle": libelle})
        apps.get_model("core", "Entreprise").actuelle()
        if opts["verbosity"]:
            self.stdout.write(self.style.SUCCESS("Initialisation terminée (aucune donnée fictive créée)."))
