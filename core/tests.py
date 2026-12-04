"""Tests des règles métier de la Phase 1 (cahier des charges §37)."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from carburant import services as carb
from carburant.models import CarteCarburant, DemandeRechargement, Ravitaillement
from core.models import JournalActivite, PropositionAutomatique
from deplacements.models import Deplacement, Reservation
from evaluations.models import CritereEvaluation, Evaluation, NoteCritere
from finances.models import Client, Facture, LigneFacture, ModePaiement, Paiement
from parc.models import AffectationChauffeur, CategoriePermis, CategorieVehicule, Chauffeur, TypeCarburant, Vehicule


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_fleet", verbosity=0)
        cls.user = User.objects.create_user("gestion", password="x" * 12)
        cls.permis_b = CategoriePermis.objects.get(code="B")
        cls.gasoil = TypeCarburant.objects.get(nom="Gasoil")
        cls.cat = CategorieVehicule.objects.create(nom="4x4", tarif_km=Decimal("5000"), permis_requis=cls.permis_b)

    def vehicule(self, immat="1234 TBA", **kw):
        d = dict(code=immat, marque="Toyota", modele="Hilux", categorie=self.cat, immatriculation=immat,
                 type_carburant=self.gasoil, capacite_reservoir=Decimal("80"), km_initial=10000,
                 conso_theorique=Decimal("10"))
        d.update(kw)
        return Vehicule.objects.create(**d)

    def chauffeur(self, mat="CH001", permis=True):
        c = Chauffeur.objects.create(matricule=mat, nom="Rakoto", numero_permis=f"P{mat}")
        if permis:
            c.categories_permis.add(self.permis_b)
        return c


class VehiculesEtAffectations(Base):
    def test_creation_vehicule(self):
        v = self.vehicule()
        self.assertEqual(v.km_actuel, 10000)
        self.assertEqual(v.tarif_applicable, Decimal("5000"))
        self.assertTrue(JournalActivite.objects.filter(action="creation", module="parc").exists())

    def test_permis_incompatible(self):
        a = AffectationChauffeur(chauffeur=self.chauffeur(permis=False), vehicule=self.vehicule(),
                                 type_affectation="temporaire", debut=timezone.now())
        with self.assertRaisesMessage(ValidationError, "permis B"):
            a.full_clean()

    def test_conflit_affectations_temporaires(self):
        v, c1, c2 = self.vehicule(), self.chauffeur("A"), self.chauffeur("B")
        t = timezone.now()
        AffectationChauffeur.objects.create(chauffeur=c1, vehicule=v, type_affectation="temporaire",
                                            debut=t, fin=t + timedelta(days=3), statut="active")
        a2 = AffectationChauffeur(chauffeur=c2, vehicule=v, type_affectation="temporaire",
                                  debut=t + timedelta(days=1), fin=t + timedelta(days=2))
        with self.assertRaisesMessage(ValidationError, "Conflit"):
            a2.full_clean()

    def test_une_seule_permanente_par_vehicule_en_base(self):
        v, t = self.vehicule(), timezone.now()
        AffectationChauffeur.objects.create(chauffeur=self.chauffeur("A"), vehicule=v, type_affectation="permanente", debut=t, statut="active")
        with self.assertRaises(IntegrityError), transaction.atomic():
            AffectationChauffeur.objects.create(chauffeur=self.chauffeur("B"), vehicule=v, type_affectation="permanente", debut=t, statut="active")

    def test_historique_conserve(self):
        v, c, t = self.vehicule(), self.chauffeur(), timezone.now()
        a1 = AffectationChauffeur.objects.create(chauffeur=c, vehicule=v, type_affectation="permanente", debut=t, statut="active")
        a1.statut, a1.fin = "terminee", t + timedelta(days=1)
        a1.save()
        AffectationChauffeur.objects.create(chauffeur=c, vehicule=self.vehicule("5678 TBB"), type_affectation="permanente",
                                            debut=t + timedelta(days=1), statut="active")
        self.assertEqual(c.affectations.count(), 2)
        self.assertEqual(c.vehicule_actuel.immatriculation, "5678 TBB")


class Evaluations(Base):
    def test_note_ponderee_43_sur_50_donne_86(self):
        ev = Evaluation.objects.create(chauffeur=self.chauffeur(), evaluateur=self.user)
        notes = [5, 5, 4, 4, 4, 5, 4, 4, 4, 4]  # 43/50
        for crit, n in zip(CritereEvaluation.objects.all()[:10], notes):
            NoteCritere.objects.create(evaluation=ev, critere=crit, note=n)
        ev.valider(self.user)
        self.assertEqual(ev.note_finale, Decimal("86.00"))
        self.assertEqual(ev.appreciation, "Très bien")

    def test_coefficient_historique_conserve(self):
        ev = Evaluation.objects.create(chauffeur=self.chauffeur(), evaluateur=self.user)
        crit = CritereEvaluation.objects.first()
        NoteCritere.objects.create(evaluation=ev, critere=crit, note=3)
        crit.coefficient = 4
        crit.save()
        self.assertEqual(ev.notes.get().coefficient, Decimal("1"))


class Carburant(Base):
    def carte(self, solde="500000", seuil="100000"):
        return CarteCarburant.objects.create(numero="C-01", fournisseur="Jovena", vehicule=self.vehicule(),
                                             solde_initial=Decimal(solde), seuil_minimal=Decimal(seuil),
                                             montant_recharge_habituel=Decimal("400000"))

    def test_recharge_et_solde(self):
        c = self.carte()
        carb.enregistrer_transaction(c, "recharge", 200000, self.user)
        c.refresh_from_db()
        self.assertEqual(c.solde_actuel, Decimal("700000"))
        self.assertEqual(c.solde_recalcule(), c.solde_actuel)

    def test_solde_insuffisant(self):
        with self.assertRaisesMessage(ValidationError, "Solde insuffisant"):
            carb.enregistrer_transaction(self.carte(), "consommation", 600000, self.user)

    def test_transaction_non_modifiable_et_annulation(self):
        c = self.carte()
        t = carb.enregistrer_transaction(c, "recharge", 100000, self.user)
        with self.assertRaises(ValidationError):
            t.save()
        carb.enregistrer_transaction(c, "annulation", 1, self.user, annule=t)
        c.refresh_from_db()
        self.assertEqual(c.solde_actuel, Decimal("500000"))

    def test_ravitaillement_deduit_la_carte_et_alerte_seuil(self):
        c = self.carte()
        r = Ravitaillement.objects.create(date=timezone.now(), vehicule=c.vehicule, carte=c, type_carburant=self.gasoil,
                                          quantite_litres=Decimal("60"), prix_litre=Decimal("6500"), kilometrage=10500)
        self.assertEqual(r.montant, Decimal("390000"))
        carb.valider_ravitaillement(r, self.user)
        c.refresh_from_db()
        self.assertEqual(c.solde_actuel, Decimal("110000"))
        # Deuxième débit : passe sous le seuil -> une seule demande en brouillon
        carb.enregistrer_transaction(c, "consommation", 20000, self.user)
        carb.enregistrer_transaction(c, "consommation", 10000, self.user)
        demandes = DemandeRechargement.objects.filter(carte=c)
        self.assertEqual(demandes.count(), 1)
        self.assertEqual(demandes.get().statut, "brouillon")
        c.vehicule.refresh_from_db()
        self.assertEqual(c.vehicule.km_actuel, 10500)

    def test_anomalie_quantite_superieure_au_reservoir(self):
        c = self.carte()
        r = Ravitaillement.objects.create(date=timezone.now(), vehicule=c.vehicule, carte=c, type_carburant=self.gasoil,
                                          quantite_litres=Decimal("95"), prix_litre=Decimal("1000"), kilometrage=10100)
        with self.assertRaisesMessage(ValidationError, "capacité du réservoir"):
            carb.valider_ravitaillement(r, self.user)
        r.refresh_from_db()
        self.assertEqual(r.statut, "brouillon")

    def test_recharge_seulement_a_confirmation(self):
        c = self.carte(solde="50000")
        d = carb.verifier_seuil(c)
        c.refresh_from_db()
        self.assertEqual(c.solde_actuel, Decimal("50000"))
        d.statut, d.montant_valide = "approuvee", Decimal("300000")
        d.save()
        carb.confirmer_recharge(d, self.user)
        c.refresh_from_db()
        self.assertEqual(c.solde_actuel, Decimal("350000"))


class Deplacements(Base):
    def test_distance_et_cout(self):
        d = Deplacement.objects.create(vehicule=self.vehicule(), chauffeur=self.chauffeur(), depart_reel=timezone.now(),
                                       km_depart=10000, km_retour=10100)
        self.assertEqual(d.distance_reelle, 100)
        self.assertEqual(d.cout, Decimal("500000"))  # 100 km × 5 000 Ar

    def test_km_retour_incoherent(self):
        d = Deplacement(vehicule=self.vehicule(), chauffeur=self.chauffeur(), depart_reel=timezone.now(),
                        km_depart=10000, km_retour=9000, tarif_km_applique=5000)
        with self.assertRaisesMessage(ValidationError, "inférieur"):
            d.full_clean()

    def test_double_reservation(self):
        v, t = self.vehicule(), timezone.now()
        Reservation.objects.create(vehicule=v, debut=t, fin=t + timedelta(hours=5))
        r2 = Reservation(vehicule=v, debut=t + timedelta(hours=2), fin=t + timedelta(hours=8))
        with self.assertRaisesMessage(ValidationError, "Double réservation"):
            r2.full_clean()


class Facturation(Base):
    def facture(self):
        from core.models import Societe
        em, _ = Societe.objects.get_or_create(sigle="IMM", defaults={"nom": "Institut Médical de Madagascar"})
        f = Facture.objects.create(client=Client.objects.create(nom="Service Logistique"), societe_emettrice=em)
        LigneFacture.objects.create(facture=f, description="Déplacement Tana–Antsirabe", quantite=170, prix_unitaire=5000)
        f.recalculer()
        f.save()
        return f

    def test_brouillon_puis_numero_definitif(self):
        f = self.facture()
        self.assertIsNone(f.numero)
        self.assertEqual(f.total, Decimal("850000"))
        f.valider(self.user)
        self.assertTrue(f.numero.startswith("FAC-IMM-"))
        f2 = self.facture()
        f2.valider(self.user)
        self.assertNotEqual(f.numero, f2.numero)

    def test_paiements_et_statuts(self):
        f = self.facture()
        f.valider(self.user)
        mode = ModePaiement.objects.get(nom="Espèces")
        Paiement.objects.create(facture=f, montant=Decimal("350000"), mode=mode)
        f.refresh_from_db()
        self.assertEqual(f.statut, "partielle")
        self.assertEqual(f.reste_a_payer, Decimal("500000"))
        p = Paiement(facture=f, montant=Decimal("600000"), mode=mode)
        with self.assertRaisesMessage(ValidationError, "dépasse"):
            p.full_clean()
        Paiement.objects.create(facture=f, montant=Decimal("500000"), mode=mode)
        f.refresh_from_db()
        self.assertEqual(f.statut, "payee")

    def test_facture_validee_non_modifiable_et_annulation_tracee(self):
        f = self.facture()
        f.valider(self.user)
        f.remise = Decimal("1000")
        with self.assertRaises(ValidationError):
            f.save()
        f.refresh_from_db()
        f.annuler(self.user, "Erreur de client")
        self.assertTrue(JournalActivite.objects.filter(action="annulation", motif="Erreur de client").exists())


class Automatisation(Base):
    def test_cycle_brouillon_modification_validation(self):
        p = PropositionAutomatique.objects.create(type_proposition="rechargement", titre="Recharge carte C-01",
                                                  donnees_proposees={"montant": 400000})
        p.modifier({"montant": 300000})
        appliques = []
        p.valider(self.user, appliquer=appliques.append)
        self.assertEqual(appliques, [{"montant": 300000}])
        self.assertTrue(JournalActivite.objects.filter(action="proposition_corrigee").exists())
        with self.assertRaises(ValidationError):
            p.modifier({"montant": 1})

    def test_journal_protege(self):
        j = JournalActivite.objects.first()
        with self.assertRaises(ValidationError):
            j.save()
        with self.assertRaises(ValidationError):
            j.delete()


class AccesEtSecurite(TestCase):
    def setUp(self):
        call_command("init_fleet", verbosity=0)

    def installer(self):
        return self.client.post("/installation/", {
            "username": "toky", "password1": "Parc-Auto-2026!", "password2": "Parc-Auto-2026!",
            "question": "Quel est votre plat préféré ?", "reponse": "Romazava"})

    def test_installation_en_ligne_puis_page_fermee(self):
        self.assertRedirects(self.client.get("/connexion/"), "/installation/", fetch_redirect_response=False)
        self.assertRedirects(self.installer(), "/", fetch_redirect_response=False)
        u = User.objects.get(username="toky")
        self.assertTrue(u.is_superuser and u.groups.filter(name="Administrateur").exists())
        self.assertTrue(u.question_secrete.verifier("  ROMAZAVA "))
        self.assertEqual(self.client.get("/").status_code, 200)  # tableau de bord
        self.client.logout()
        self.assertRedirects(self.client.get("/installation/"), "/connexion/", fetch_redirect_response=False)

    def test_blocage_apres_5_echecs(self):
        self.installer()
        self.client.logout()
        for _ in range(5):
            r = self.client.post("/connexion/", {"username": "toky", "password": "mauvais"})
        r = self.client.post("/connexion/", {"username": "toky", "password": "Parc-Auto-2026!"})
        self.assertContains(r, "Trop de tentatives")

    def test_mot_de_passe_oublie_par_question(self):
        self.installer()
        self.client.logout()
        self.client.post("/mot-de-passe-oublie/", {"username": "TOKY"})
        r = self.client.get("/mot-de-passe-oublie/")
        self.assertContains(r, "plat préféré")
        r = self.client.post("/mot-de-passe-oublie/", {"reponse": "faux", "password1": "Nouveau-2026!x", "password2": "Nouveau-2026!x"})
        self.assertContains(r, "Réponse incorrecte")
        r = self.client.post("/mot-de-passe-oublie/", {"reponse": "romazava", "password1": "Nouveau-2026!x", "password2": "Nouveau-2026!x"})
        self.assertRedirects(r, "/connexion/", fetch_redirect_response=False)
        self.assertTrue(User.objects.get(username="toky").check_password("Nouveau-2026!x"))

    def test_question_secrete_obligatoire(self):
        User.objects.create_superuser("chef", password="Parc-Auto-2026!")
        self.client.post("/connexion/", {"username": "chef", "password": "Parc-Auto-2026!"})
        self.assertRedirects(self.client.get("/admin/"), "/securite/question/", fetch_redirect_response=False)

    def test_role_donne_acces(self):
        from django.contrib.auth.models import Group
        u = User.objects.create_user("chauffeur1", password="Parc-Auto-2026!")
        u.groups.add(Group.objects.get(name="Chauffeur"))
        u.refresh_from_db()
        self.assertTrue(u.is_staff)
