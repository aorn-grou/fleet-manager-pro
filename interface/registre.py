"""
Registre des modules : chaque entrée décrit une page du menu (liste, fiche, formulaire).
Le menu suit la structure du cahier des charges (§5).
"""
from dataclasses import dataclass, field
from typing import Callable, Optional

from django.apps import apps


@dataclass
class Module:
    cle: str
    modele: str                      # "app.Modele"
    titre: str
    icone: str                       # nom d'icône Lucide
    colonnes: list
    recherche: list = field(default_factory=list)
    filtres: list = field(default_factory=list)       # champs à choix proposés en filtre
    exclure: list = field(default_factory=list)       # champs non modifiables dans le formulaire
    lignes: list = field(default_factory=list)        # (modele, clé étrangère, champs) : lignes éditables
    actions: list = field(default_factory=list)       # noms d'actions (voir actions.py)
    lecture_seule: bool = False
    filtre_defaut: Optional[dict] = None
    sous_titre: str = ""
    reference: bool = False                           # liste de référence (Paramètres)
    tri: Optional[list] = None

    @property
    def model(self):
        return apps.get_model(self.modele)

    def perm(self, action):
        m = self.model._meta
        return f"{m.app_label}.{action}_{m.model_name}"


M = Module
MODULES = [
    # Gestion du parc
    M("vehicules", "parc.Vehicule", "Véhicules", "car",
      ["immatriculation", "marque", "modele", "societe", "categorie", "statut", "km_actuel", "conso_moyenne", "chauffeur_principal"],
      ["immatriculation", "marque", "modele", "code", "numero_chassis", "numero_vignette", "societe__sigle"], ["societe", "statut", "categorie", "type_carburant"],
      sous_titre="Fiches et statuts de tous les véhicules du parc"),
    M("motos", "parc.Vehicule", "Motos", "bike",
      ["immatriculation", "marque", "modele", "societe", "statut", "km_actuel", "conso_moyenne", "chauffeur_principal"],
      ["immatriculation", "marque", "modele", "code", "numero_chassis", "numero_vignette", "societe__sigle"], ["societe", "statut", "type_carburant"],
      filtre_defaut={"categorie__nom__icontains": "moto"},
      sous_titre="Les motos du parc (elles apparaissent aussi dans Véhicules)"),
    M("chauffeurs", "parc.Chauffeur", "Chauffeurs", "id-card",
      ["matricule", "nom", "prenom", "societe", "telephone", "fonction", "statut", "date_expiration_permis"],
      ["matricule", "nom", "prenom", "numero_permis", "telephone", "societe__sigle"], ["societe", "statut"],
      sous_titre="Conducteurs, permis et disponibilités"),
    M("affectations", "parc.AffectationChauffeur", "Affectations", "link",
      ["numero", "chauffeur", "vehicule", "type_affectation", "debut", "fin", "statut"],
      ["numero", "chauffeur__nom", "vehicule__immatriculation"], ["type_affectation", "statut"],
      exclure=["deplacement"], sous_titre="Qui conduit quel véhicule, et quand"),
    M("evaluations", "evaluations.Evaluation", "Évaluations", "star",
      ["numero", "date", "chauffeur", "frequence", "note_finale", "appreciation", "statut"],
      ["numero", "chauffeur__nom"], ["statut", "frequence"], exclure=["statut"],
      lignes=[("evaluations.NoteCritere", "evaluation", ["critere", "note", "commentaire"])],
      actions=["valider_evaluation"], sous_titre="Notes pondérées sur 100, validées par l'évaluateur"),
    M("indisponibilites", "parc.DisponibiliteChauffeur", "Absences, congés et maladies", "calendar-days",
      ["chauffeur", "type_indisponibilite", "debut", "fin", "motif"], ["chauffeur__nom", "motif"],
      ["type_indisponibilite"], sous_titre="Congés, absences et suspensions des chauffeurs"),
    # Déplacements
    M("demandes", "deplacements.DemandeDeplacement", "Demandes de déplacement", "clipboard-list",
      ["numero", "type_course", "societe", "departement", "destination", "depart_prevu", "vehicule_demande", "cout_estime", "statut"],
      ["numero", "destination", "lieu_depart", "motif", "societe__sigle", "societe_facturee__sigle", "departement__nom"],
      ["statut", "type_course", "societe", "societe_facturee", "departement"],
      exclure=["statut", "motif_refus", "distance_source"],
      lignes=[("deplacements.Passager", "demande", ["nom", "fonction"])],
      actions=["soumettre_demande", "approuver_demande", "refuser_demande", "annuler_demande", "preparer_facture"],
      sous_titre="Du brouillon à la facturation"),
    M("reservations", "deplacements.Reservation", "Réservations", "calendar-check",
      ["vehicule", "chauffeur", "debut", "fin", "statut", "demande"], ["vehicule__immatriculation"], ["statut"],
      actions=["annuler_reservation"], sous_titre="Doubles réservations bloquées automatiquement"),
    M("en-cours", "deplacements.Deplacement", "Déplacements en cours", "navigation",
      ["vehicule", "chauffeur", "depart_reel", "km_depart", "statut"], ["vehicule__immatriculation", "chauffeur__nom"],
      filtre_defaut={"statut": "en_cours"}, exclure=["statut"], sous_titre="Véhicules actuellement sur la route"),
    M("deplacements", "deplacements.Deplacement", "Historique des déplacements", "route",
      ["vehicule", "chauffeur", "depart_reel", "distance_reelle", "cout", "statut"],
      ["vehicule__immatriculation", "chauffeur__nom"], ["statut"], exclure=["statut"],
      sous_titre="Distance réelle = km retour − km départ ; coût = distance × tarif"),
    # Carburant
    M("cartes", "carburant.CarteCarburant", "Cartes carburant", "credit-card",
      ["numero", "fournisseur", "societe", "vehicule", "porteur", "solde_actuel", "montant_recharge_habituel", "statut"],
      ["numero", "fournisseur", "porteur", "vehicule__immatriculation", "societe__sigle"],
      ["statut", "societe"], sous_titre="Le solde ne change que par des transactions justifiées"),
    M("ravitaillements", "carburant.Ravitaillement", "Ravitaillements", "fuel",
      ["numero", "date", "vehicule", "nom_personne", "quantite_litres", "montant", "kilometrage", "consommation", "justificatif", "statut"],
      ["numero", "numero_ticket", "vehicule__immatriculation", "station", "nom_personne"], ["statut", "plein_complet"],
      exclure=["statut", "anomalies_verifiees"], actions=["valider_ravitaillement", "valider_ravitaillement_force"],
      sous_titre="Montant = litres × prix ; anomalies détectées avant validation"),
    M("rechargements", "carburant.DemandeRechargement", "Demandes de rechargement", "battery-charging",
      ["numero", "carte", "solde_au_moment", "montant_propose", "montant_valide", "statut"], ["numero", "carte__numero"],
      ["statut"], exclure=["statut", "solde_au_moment", "seuil_minimal", "calcul_explique"],
      actions=["soumettre_recharge", "approuver_recharge", "refuser_recharge", "confirmer_recharge"],
      sous_titre="Toute recharge est demandée ici puis validée par l'administrateur : l'argent sort de la caisse seulement après"),
    M("transactions", "carburant.TransactionCarte", "Historique des transactions", "arrow-left-right",
      ["reference", "date", "carte", "type_operation", "montant", "solde_avant", "solde_apres"],
      ["reference", "carte__numero"], ["type_operation"], lecture_seule=True,
      sous_titre="Registre non modifiable des mouvements de cartes"),
    # Maintenance
    M("entretiens", "maintenance.Entretien", "Entretiens et réparations", "wrench",
      ["vehicule", "type_entretien", "nature", "date", "garage", "cout_total", "statut"],
      ["vehicule__immatriculation", "garage", "description"], ["statut", "nature", "urgence"]),
    M("planning-entretien", "maintenance.PlanEntretien", "Planning des entretiens", "calendar-clock",
      ["vehicule", "type_entretien", "prochaine_date", "prochain_km", "statut"], ["vehicule__immatriculation"], ["statut"],
      exclure=["entretien_realise"]),
    M("incidents", "maintenance.Incident", "Incidents", "triangle-alert",
      ["numero", "date", "vehicule", "chauffeur", "type_incident", "gravite", "statut"],
      ["numero", "type_incident", "description"], ["gravite", "statut", "responsabilite"],
      sous_titre="Associer un chauffeur n'établit pas sa responsabilité"),
    M("visites", "maintenance.VisiteTechnique", "Visites techniques", "clipboard-check",
      ["vehicule", "date_visite", "date_prochaine", "centre", "resultat"], ["vehicule__immatriculation", "centre"],
      ["resultat"]),
    M("assurances", "maintenance.PoliceAssurance", "Assurances", "shield-check",
      ["vehicule", "compagnie", "numero_police", "date_debut", "date_expiration", "montant"],
      ["numero_police", "compagnie", "vehicule__immatriculation"]),
    M("documents", "core.Document", "Documents", "folder-open",
      ["titre", "type_document", "date_expiration", "cree_le"], ["titre"], ["type_document"], lecture_seule=True,
      sous_titre="Pièces jointes des véhicules, chauffeurs et opérations"),
    # Finances
    M("factures", "finances.Facture", "Facturation", "receipt",
      ["numero", "date", "societe_emettrice", "societe_cliente", "client", "total", "montant_paye", "statut"],
      ["numero", "client__nom", "societe_emettrice__sigle", "societe_cliente__sigle", "societe_emettrice__nom", "societe_cliente__nom"],
      ["statut", "societe_emettrice", "societe_cliente"],
      exclure=["statut"], lignes=[("finances.LigneFacture", "facture", ["description", "deplacement", "quantite", "prix_unitaire"])],
      actions=["valider_facture", "annuler_facture", "creer_avoir"], sous_titre="Émise au nom d'une société, facturée à une autre · numéro définitif à la validation"),
    M("paiements", "finances.Paiement", "Paiements", "wallet",
      ["reference", "date", "facture", "nature", "montant", "mode", "reference_externe", "statut"],
      ["reference", "facture__numero", "payeur", "reference_externe"], ["statut", "mode", "nature"]),
    M("caisse-mouvements", "finances.MouvementCaisse", "Mouvements de caisse", "landmark",
      ["numero", "date", "sens", "categorie", "libelle", "montant", "mode", "source"], ["numero", "libelle", "beneficiaire", "categorie"],
      ["sens", "source", "societe", "mode"], sous_titre="Entrées et sorties d'argent ; la page Caisse montre le solde"),
    M("depenses", "finances.Depense", "Dépenses", "banknote",
      ["date", "categorie", "vehicule", "montant", "fournisseur", "source"], ["fournisseur", "vehicule__immatriculation"],
      ["categorie", "source"], exclure=["source"]),
    M("prestataires", "core.Prestataire", "Prestataires", "handshake",
      ["nom", "type_prestation", "telephone", "lieu", "actif"], ["nom", "contacts", "lieu"], ["type_prestation", "actif"],
      sous_titre="Carburant, assurance, garages, pièces, GPS : qui contacter"),
    M("clients", "finances.Client", "Clients", "building-2", ["nom", "contact", "telephone", "email", "actif"],
      ["nom", "contact", "nif"], ["actif"]),
    # Administration
    M("journal", "core.JournalActivite", "Journal des activités", "history",
      ["date", "utilisateur", "action", "module", "reference"], ["reference", "motif", "utilisateur__username"],
      ["action", "module"], lecture_seule=True, sous_titre="Toutes les opérations, protégées contre la modification"),
    M("societes", "core.Societe", "Sociétés", "building", ["logo", "sigle", "nom", "telephone", "nif", "active"],
      ["nom", "sigle", "nif"], ["active"], sous_titre="Sociétés du groupe : véhicules, chauffeurs et factures"),
    # Listes de référence (Paramètres)
    M("departements", "core.Departement", "Services et départements", "network", ["nom", "code", "responsable", "actif"], ["nom"], reference=True),
    M("categories-vehicule", "parc.CategorieVehicule", "Types de véhicule et tarifs", "truck", ["nom", "tarif_km", "permis_requis"], ["nom"], reference=True),
    M("types-carburant", "parc.TypeCarburant", "Types de carburant", "droplet", ["nom"], ["nom"], reference=True),
    M("permis", "parc.CategoriePermis", "Catégories de permis", "badge-check", ["code", "libelle"], ["code"], reference=True),
    M("types-entretien", "maintenance.TypeEntretien", "Types d'entretien", "settings-2", ["nom", "intervalle_km", "intervalle_jours", "actif"], ["nom"], reference=True),
    M("criteres", "evaluations.CritereEvaluation", "Critères d'évaluation", "list-checks", ["ordre", "nom", "coefficient", "note_max", "actif"], ["nom"], reference=True, tri=["ordre"]),
    M("baremes", "evaluations.BaremeAppreciation", "Barèmes d'appréciation", "gauge", ["libelle", "note_min"], ["libelle"], reference=True),
    M("modes-paiement", "finances.ModePaiement", "Modes de paiement", "hand-coins", ["nom", "actif"], ["nom"], reference=True),
    M("taxes", "finances.Taxe", "Taxes", "percent", ["nom", "taux", "active"], ["nom"], reference=True),
    M("categories-depense", "finances.CategorieDepense", "Catégories de dépense", "tags", ["nom", "cout_exploitation"], ["nom"], reference=True),
]
PAR_CLE = {m.cle: m for m in MODULES}


def module_pour_modele(model):
    for m in MODULES:
        if m.model is model and not m.filtre_defaut:
            return m
    return None


# Menu principal (cahier des charges §5). "url" pour les pages spéciales, sinon clé de module.
MENU = [
    ("Vue générale", [("Tableau de bord", "layout-dashboard", "url:/"), ("Assistant intelligent", "sparkles", "url:/assistant/"),
                      ("Notifications", "bell", "url:/notifications/")]),
    ("Gestion du parc", ["vehicules", "motos", ("Km depuis capture GPS", "scan-text", "url:/gps-capture/"),
                         "chauffeurs", ("Planning des chauffeurs", "calendar-range", "url:/planning-chauffeurs/"),
                         "affectations", "evaluations", "indisponibilites"]),
    ("Déplacements", ["demandes", ("Créer depuis WhatsApp", "message-circle", "url:/whatsapp/"), "reservations", "en-cours", "deplacements"]),
    ("Carburant", ["cartes", ("État carburant du mois", "receipt", "url:/etat-carburant/"), "ravitaillements", "rechargements", "transactions"]),
    ("Maintenance", ["entretiens", "planning-entretien", "incidents", "visites", "assurances", "prestataires", "documents",
                     ("Photos : exporter et libérer", "hard-drive-download", "url:/photos/")]),
    ("Finances", ["factures", "paiements", ("Caisse", "landmark", "url:/caisse/"), "depenses", "clients"]),
    ("Administration", ["societes", ("Import / Export Excel et PDF", "file-spreadsheet", "url:/import-export/"),
                        ("Dossier du parc (Excel)", "folder-down", "url:/dossier-parc/"),
                        ("Utilisateurs et rôles", "users", "url:/utilisateurs/"), "journal",
                        ("Paramètres", "settings", "url:/parametres/")]),
]
