# Fleet Manager Pro — MMT

Logiciel de gestion de parc automobile (véhicules, chauffeurs, affectations, déplacements,
carburant, maintenance, évaluations, facturation). Django 5.2, Python 3.10+, en français,
Ariary, fuseau Indian/Antananarivo.

## Avancement
- **Phase 1 — terminée** : base de données complète (47 tables métier + utilisateurs, rôles et permissions de Django), règles métier de base,
  rôles et permissions, journal des activités protégé, cycle Brouillon → Validation,
  administration utilisable, 31 tests automatiques.
- **Design et sécurité** : pages d'accès modernes (logo MMT, palette du cahier des charges, mode sombre),
  tableau de bord avec chiffres réels et alertes, question secrète obligatoire, mot de passe oublié en ligne,
  blocage 15 min après 5 échecs, premier administrateur créé en ligne.
- **Nouvelle interface** : menu latéral complet (7 catégories du cahier des charges), tableau de bord avec
  8 indicateurs, 4 graphiques, résumé intelligent, alertes et activité récente ; pages de tous les modules
  (listes avec recherche et filtres, fiches, formulaires avec lignes, boutons de validation) ; assistant
  intelligent (9 questions, réponses calculées sur les données réelles) ; utilisateurs et rôles en ligne ;
  paramètres ; mode sombre ; adapté au téléphone. Icônes, graphiques et police servis localement.
- **Multi-sociétés** : IMM, AROVY Healthcare, VOAHARY (logos fournis) ; véhicules et chauffeurs rattachés à une
  société ; demande au nom d'une société et facturée à une autre ; facture préparée depuis la demande ;
  numérotation par société émettrice (FAC-SIGLE-AAAA-NNNNN) ; facture A4 imprimable avec logo et somme en lettres.
- Phases suivantes : interface moderne (design system), tableaux de bord, planning,
  cartographie, rapports PDF/Excel, importation, assistant intelligent.

## Règles importantes déjà en place
- Solde des cartes carburant modifiable **uniquement** par transaction (verrou, atomique).
- Transactions et journal des activités non modifiables : correction par annulation.
- Factures : brouillon sans numéro, numéro définitif sans doublon à la validation,
  correction par avoir ou annulation tracée.
- Notes d'évaluation pondérées, coefficients historiques conservés.
- Conflits d'affectation et doubles réservations détectés ; contraintes en base.
- Aucune donnée fictive livrée.

## Installation (développement)
```sh
pip install -r requirements.txt
FLEET_DEBUG=1 python manage.py migrate
FLEET_DEBUG=1 python manage.py init_fleet
FLEET_DEBUG=1 python manage.py createsuperuser
FLEET_DEBUG=1 python manage.py test core
```

## PythonAnywhere
Première installation : voir `docs/INSTALLATION_PYTHONANYWHERE.md`.
Mises à jour : `bash ~/fleet-manager-pro/deployer.sh` puis rien d'autre.

## Services externes (non inclus, à configurer plus tard)
Google Maps (clé API), envoi d'e-mails (SMTP), IA générative, GPS réel, API fournisseur
carburant, base MySQL/PostgreSQL (compte PythonAnywhere payant).
