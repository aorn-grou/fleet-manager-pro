from django.core.exceptions import ValidationError
"""Tests de la nouvelle interface : toutes les pages s'ouvrent, actions métier, droits."""
from datetime import timedelta
from decimal import Decimal
import json

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import Notification, QuestionSecrete
from deplacements.models import Deplacement
from deplacements.models import DemandeDeplacement, Reservation
from parc.models import CategoriePermis, CategorieVehicule, TypeCarburant, Vehicule

from .registre import MODULES


def avec_question(u):
    q = QuestionSecrete(utilisateur=u, question="Q ?")
    q.definir_reponse("rep")
    q.save()
    return u


class Interface(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_fleet", verbosity=0)
        cls.admin = avec_question(User.objects.create_superuser("admin", password="Parc-Auto-2026!"))
        cls.cat = CategorieVehicule.objects.create(nom="4x4", tarif_km=5000, permis_requis=CategoriePermis.objects.get(code="B"))
        cls.v = Vehicule.objects.create(code="V1", marque="Toyota", modele="Hilux", categorie=cls.cat, immatriculation="1234 TBA",
                                        type_carburant=TypeCarburant.objects.get(nom="Gasoil"), capacite_reservoir=80)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_toutes_les_pages_s_ouvrent(self):
        for url in ["/", "/assistant/", "/notifications/", "/utilisateurs/", "/utilisateurs/nouveau/", "/parametres/",
                    "/recherche/?q=toy"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        for code in ["vehicules", "chauffeurs", "conso", "depenses", "cartes", "entretiens", "assurances", "factures", "couts"]:
            self.assertEqual(self.client.get(f"/assistant/?q={code}").status_code, 200)
        for m in MODULES:
            self.assertEqual(self.client.get(f"/m/{m.cle}/").status_code, 200, m.cle)
            if not m.lecture_seule:
                self.assertEqual(self.client.get(f"/m/{m.cle}/nouveau/").status_code, 200, m.cle)
        self.assertEqual(self.client.get(f"/m/vehicules/{self.v.pk}/").status_code, 200)
        self.assertContains(self.client.get("/m/vehicules/?q=1234"), "1234 TBA")

    def test_vehicule_hors_service_refuse(self):
        hs = Vehicule.objects.create(code="V2", marque="Fiat", modele="Ducato", categorie=self.cat, immatriculation="8857 TBR",
                                     type_carburant=TypeCarburant.objects.get(nom="Gasoil"), capacite_reservoir=80,
                                     statut="immobilise")
        t = (timezone.localtime() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        f = (timezone.localtime() + timedelta(days=1, hours=3)).strftime("%Y-%m-%dT%H:%M")
        donnees = {"demandeur": self.admin.pk, "type_course": "planifiee", "depart_prevu": t, "retour_prevu": f,
                   "lieu_depart": "IMM Anosy", "destination": "Ivandry", "motif": "Course", "nb_passagers": 1,
                   "vehicule_demande": hs.pk, "l0-TOTAL_FORMS": 0, "l0-INITIAL_FORMS": 0}
        r = self.client.post("/m/demandes/nouveau/", donnees)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Hors service")
        self.assertContains(r, "1234 TBA")  # véhicule disponible proposé
        msgs = [str(m) for m in r.context["messages"]]
        self.assertTrue(any(m.startswith("Véhicule : Le véhicule 8857 TBR") for m in msgs), msgs)  # message précis en haut
        self.assertFalse(DemandeDeplacement.objects.exists())
        donnees["vehicule_demande"] = self.v.pk
        donnees["nb_passagers"] = 9  # trop de passagers : enregistré quand même, avec un avertissement
        r = self.client.post("/m/demandes/nouveau/", donnees, follow=True)
        self.assertEqual(DemandeDeplacement.objects.count(), 1)
        self.assertContains(r, "9 passagers pour")

    def test_annuler_course_libere_vehicule(self):
        from deplacements.models import DemandeDeplacement as D
        t = timezone.now() + timedelta(days=1)
        d = D.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=2), lieu_depart="IMM Anosy",
                             destination="Ivandry", motif="Course", nb_passagers=1, vehicule_demande=self.v, statut="en_attente")
        self.client.post(f"/m/demandes/{d.pk}/action/approuver_demande/")
        self.v.refresh_from_db(); self.assertEqual(self.v.statut, "reserve")
        r = self.client.post(f"/m/demandes/{d.pk}/action/annuler_demande/", {"motif": ""}, follow=True)
        d.refresh_from_db(); self.assertEqual(d.statut, "reservee")  # motif obligatoire
        self.client.post(f"/m/demandes/{d.pk}/action/annuler_demande/", {"motif": "Rendez-vous reporté"})
        d.refresh_from_db(); self.v.refresh_from_db()
        self.assertEqual(d.statut, "annulee")
        self.assertEqual(self.v.statut, "disponible")
        self.assertFalse(d.reservations.filter(statut="active").exists())
        from deplacements.models import Deplacement
        dep = Deplacement(demande=d, vehicule=self.v, depart_reel=timezone.now(), km_depart=0)
        with self.assertRaises(ValidationError):
            dep.full_clean()  # pas de départ sur une course annulée

    def test_consommation_calculee(self):
        from carburant.models import Ravitaillement
        from carburant.services import valider_ravitaillement
        g = TypeCarburant.objects.get(nom="Gasoil")
        self.v.type_carburant = g; self.v.save()
        t = timezone.now() - timedelta(days=2)
        r1 = Ravitaillement.objects.create(date=t, vehicule=self.v, type_carburant=g, quantite_litres=40, prix_litre=5000, kilometrage=1000)
        valider_ravitaillement(r1, self.admin)
        r2 = Ravitaillement.objects.create(date=t + timedelta(days=1), vehicule=self.v, type_carburant=g, quantite_litres=20,
                                           prix_litre=5000, kilometrage=1200)
        self.assertEqual(r2.km_parcourus, 200)
        self.assertEqual(str(r2.consommation), "10.0")
        self.assertEqual(r2.cout_km, 500)
        valider_ravitaillement(r2, self.admin)
        self.v.refresh_from_db()
        self.assertEqual(str(self.v.conso_moyenne), "10.0")
        self.assertEqual(self.v.cout_km_carburant, 500)
        self.assertContains(self.client.get("/assistant/?q=conso-reelle"), "10,0 L/100 km")

    def test_excel_export_modele_import(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook, load_workbook
        r = self.client.get("/m/vehicules/exporter/")
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertIn("Immatriculation", [c.value for c in ws[1]])
        self.assertEqual(ws.max_row, 2)  # le véhicule de test
        r = self.client.get("/m/vehicules/modele-excel/")
        entetes = [c.value for c in load_workbook(io.BytesIO(r.content)).active[1]]
        self.assertIn("Immatriculation *", entetes)
        wb = Workbook(); ws = wb.active
        ws.append(["Identifiant *", "Marque *", "Modèle *", "Type de véhicule *", "Immatriculation *", "Type carburant *",
                   "Capacité du réservoir (L) *", "Statut"])
        ws.append(["IMM-L200", "Mitsubishi", "L200", self.cat.nom, "5548 TBF", "gasoil", 75, "Disponible"])
        ws.append(["MMT-DUC", "Fiat", "Ducato", self.cat.nom, "8857 TBR", "Gasoil", 90, "Hors service (HS)"])
        ws.append(["X", "Y", "Z", "Inconnu", "0000 AAA", "Gasoil", 50, ""])
        flux = io.BytesIO(); wb.save(flux)
        fichier = SimpleUploadedFile("parc.xlsx", flux.getvalue())
        r = self.client.post("/m/vehicules/importer/", {"fichier": fichier})
        self.assertContains(r, "3 lignes prêtes")  # « Inconnu » : nouveau type de véhicule créé à l'importation
        self.assertContains(r, "sera créé")
        from parc.models import CategorieVehicule
        self.assertFalse(CategorieVehicule.objects.filter(nom="Inconnu").exists())  # rien créé pendant la vérification
        self.assertFalse(Vehicule.objects.filter(immatriculation="5548 TBF").exists())  # rien avant confirmation
        lot = r.context["lot"]
        r = self.client.post("/m/vehicules/importer/", {"etape": "confirmer", "lot": lot.pk}, follow=True)
        self.assertTrue(Vehicule.objects.filter(immatriculation="5548 TBF", statut="disponible").exists())
        self.assertTrue(Vehicule.objects.filter(immatriculation="8857 TBR", statut="immobilise").exists())
        self.assertTrue(Vehicule.objects.filter(immatriculation="0000 AAA", categorie__nom="Inconnu").exists())

    def test_centre_import_classeur_terrain(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook, load_workbook
        from core.models import Prestataire
        from carburant.models import CarteCarburant
        from core.models import Societe
        Societe.objects.get_or_create(sigle="IMM", defaults={"nom": "Institut Médical de Madagascar"})
        wb = Workbook(); ws = wb.active; ws.title = "COLLABORATEURS"
        ws.append(["LISTE DES PRESTATAIRES"])
        ws.append(["N°", "Nom du préstataire", "Type de prestation", "Nom et contact", "Lieu"])
        ws.append([1, "TOTAL", "CARBURANT", "Mlle FANILO : 032", "Ankorondrano"])
        ws.append([1, "TOTAL", "CARBURANT", "Mr MAMITIANA : 032", "Ankorondrano"])
        ws.append([2, "CAR ELEMENT", "IMPORTATION PIECES", "034", "Ambohimanambola"])
        c = wb.create_sheet("CARTE ET CODE")
        c.append(["INSTITUT MEDICAL DE MADAGASCAR"])
        c.append(["Numéro carte", "Immatriculation", "Porteur", "Marque", "Code"])
        c.append([7310007, "5548 TBF", "IMM", "L200", "1847"])
        c.append(["TOTAL CARTES : 1"])
        flux = io.BytesIO(); wb.save(flux)
        r = self.client.post("/import-export/", {"fichier": SimpleUploadedFile("passation.xlsx", flux.getvalue())})
        self.assertContains(r, "Reconnue comme : Prestataires")
        self.assertContains(r, "Reconnue comme : Cartes carburant")
        self.assertNotContains(r, "1847")  # le code secret n'est jamais lu
        lot = r.context["lot"]
        self.client.post("/import-export/", {"lot": lot.pk, "etape": "importer", "importer:COLLABORATEURS": "1",
                                             "importer:CARTE ET CODE": "1"})
        total = Prestataire.objects.get(nom="TOTAL")
        self.assertIn("FANILO", total.contacts); self.assertIn("MAMITIANA", total.contacts)
        self.assertEqual(Prestataire.objects.get(nom="CAR ELEMENT").type_prestation, "pieces")
        carte = CarteCarburant.objects.get(numero="7310007")
        self.assertEqual(carte.societe.sigle, "IMM"); self.assertEqual(carte.vehicule, None)
        self.assertNotIn("1847", str(carte.__dict__))
        r = self.client.get("/import-export/tout/")
        self.assertIn("Cartes carburant", load_workbook(io.BytesIO(r.content)).sheetnames)

    def test_facture_manuelle_annulation_avoir(self):
        from core.models import Societe
        from finances.models import Facture, LigneFacture, ModePaiement, Paiement
        imm, _ = Societe.objects.get_or_create(sigle="IMM", defaults={"nom": "Institut Médical de Madagascar"})
        mmt, _ = Societe.objects.get_or_create(sigle="MMT", defaults={"nom": "Madagascar Medical Technology"})
        f = Facture.objects.create(societe_emettrice=imm, societe_cliente=mmt)
        LigneFacture.objects.create(facture=f, description="Location L200 une journée", quantite=1, prix_unitaire=150000)
        self.client.post(f"/m/factures/{f.pk}/action/valider_facture/")
        f.refresh_from_db(); self.assertTrue(f.numero.startswith("FAC-IMM-"))
        self.client.post(f"/m/factures/{f.pk}/action/annuler_facture/", {"motif": "Mauvais montant"})
        f.refresh_from_db(); self.assertEqual(f.statut, "annulee")
        g = Facture.objects.create(societe_emettrice=imm, societe_cliente=mmt)
        LigneFacture.objects.create(facture=g, description="Course", quantite=1, prix_unitaire=90000)
        g.valider(self.admin)
        mode = ModePaiement.objects.first() or ModePaiement.objects.create(nom="Espèces")
        Paiement.objects.create(facture=g, montant=90000, mode=mode)
        g.refresh_from_db(); self.assertEqual(g.statut, "payee")
        r = self.client.post(f"/m/factures/{g.pk}/action/creer_avoir/", {"motif": "Course annulée par le client"}, follow=True)
        avoir = Facture.objects.get(est_avoir=True)
        self.assertEqual(avoir.total, -90000)

    def test_motos(self):
        r = self.client.get("/m/vehicules/")
        self.assertContains(r, "Ajouter une moto")
        r = self.client.get("/m/motos/nouveau/")
        self.assertContains(r, 'value="Moto"')
        moto = CategorieVehicule.objects.get(nom="Moto")
        self.assertEqual(moto.permis_requis.code, "A")
        r = self.client.post("/m/motos/nouveau/", {"marque": "Yamaha", "modele": "DT 125", "categorie": "Moto",
                             "immatriculation": "1111 TAB", "type_carburant": "Essence", "capacite_reservoir": "12",
                             "nb_places": "2", "km_initial": "0", "km_actuel": "0", "etat_general": "Bon", "statut": "Disponible"})
        self.assertEqual(r.status_code, 302, r.content.decode()[:3000] if r.status_code != 302 else "")
        r = self.client.get("/m/motos/")
        self.assertContains(r, "1111 TAB")
        self.assertNotContains(r, "1234 TBA")
        self.assertContains(self.client.get("/m/vehicules/"), "1111 TAB")

    def test_pdf_export_et_import(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from reportlab.lib.pagesizes import A4
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
        r = self.client.get("/m/vehicules/exporter-pdf/")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        flux = io.BytesIO()
        t = Table([["Nom du prestataire", "Type de prestation", "Nom et contact", "Lieu"],
                   ["JOVENA", "CARBURANT", "Mme KELAH : 020 23 694 70", "Andraharo"],
                   ["BAMADA", "CONCESSIONNAIRE", "Mme Mialy : 032 05 039 29", "Andraharo"]])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, "black")]))
        SimpleDocTemplate(flux, pagesize=A4).build([t])
        r = self.client.post("/import-export/", {"fichier": SimpleUploadedFile("prestataires.pdf", flux.getvalue())})
        self.assertContains(r, "Reconnue comme : Prestataires")
        self.client.post("/import-export/", {"lot": r.context["lot"].pk, "etape": "importer",
                                             "importer:" + r.context["feuilles"][0]["nom"]: "1"})
        from core.models import Prestataire
        self.assertTrue(Prestataire.objects.filter(nom="JOVENA", type_prestation="carburant").exists())
        self.assertTrue(Prestataire.objects.filter(nom="BAMADA").exists())

    def test_creation_par_formulaire(self):
        r = self.client.post("/m/clients/nouveau/", {"nom": "Direction technique", "actif": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertContains(self.client.get("/m/clients/"), "Direction technique")

    def test_approbation_cree_reservation(self):
        t = timezone.now() + timedelta(days=1)
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=6),
                                              lieu_depart="Tana", destination="Antsirabe", motif="Mission",
                                              vehicule_demande=self.v, distance_estimee=Decimal(170), statut="en_attente")
        self.client.post(f"/m/demandes/{d.pk}/action/approuver_demande/")
        d.refresh_from_db()
        self.assertEqual(d.statut, "reservee")
        self.assertTrue(Reservation.objects.filter(demande=d, vehicule=self.v).exists())

    def test_creation_utilisateur_avec_role(self):
        r = self.client.post("/utilisateurs/nouveau/", {"username": "rabe", "roles": [Group.objects.get(name="Chauffeur").pk],
                                                        "is_active": "on", "password": "Chauffeur-2026!"})
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="rabe")
        self.assertTrue(u.is_staff and u.groups.filter(name="Chauffeur").exists())

    def test_droits_respectes(self):
        u = avec_question(User.objects.create_user("demandeur", password="Parc-Auto-2026!"))
        u.groups.add(Group.objects.get(name="Demandeur"))
        self.client.force_login(u)
        self.assertEqual(self.client.get("/m/factures/").status_code, 403)
        self.assertEqual(self.client.get("/utilisateurs/").status_code, 403)
        self.assertEqual(self.client.get("/m/demandes/").status_code, 200)
        menu = self.client.get("/").content.decode()
        self.assertNotIn("Facturation", menu)


class RechercheEtApplication(Interface):
    def test_recherche_instantanee_avec_modifier(self):
        d = self.client.get("/recherche/api/?q=1234").json()
        veh = [g for g in d["groupes"] if g["module"] == "Véhicules"][0]
        self.assertEqual(veh["objets"][0]["url_modifier"], f"/m/vehicules/{self.v.pk}/modifier/")
        self.assertContains(self.client.get("/recherche/?q=1234"), "Modifier")

    def test_application_installable(self):
        m = self.client.get("/manifest.webmanifest").json()
        self.assertEqual(m["display"], "standalone")
        self.assertEqual(len(m["icons"]), 3)
        sw = self.client.get("/sw.js")
        self.assertEqual(sw["Service-Worker-Allowed"], "/")
        self.assertContains(self.client.get("/"), "btn-installer")
        self.client.logout()
        self.assertEqual(self.client.get("/hors-ligne/").status_code, 200)

    def test_statuts_automatiques_du_deplacement(self):
        from parc.models import Chauffeur
        from deplacements.models import Deplacement
        c = Chauffeur.objects.create(matricule="C1", nom="Rabe", numero_permis="P1")
        d = Deplacement.objects.create(vehicule=self.v, chauffeur=c, depart_reel=timezone.now(), km_depart=0)
        self.v.refresh_from_db(); c.refresh_from_db()
        self.assertEqual((self.v.statut, c.statut), ("en_deplacement", "en_deplacement"))
        d.km_retour, d.retour_reel = 120, timezone.now() + timedelta(hours=3)
        d.save()
        self.v.refresh_from_db(); c.refresh_from_db()
        self.assertEqual((self.v.statut, c.statut, self.v.km_actuel, d.statut), ("disponible", "disponible", 120, "retour"))

    def test_pages_erreur_et_mot_de_passe(self):
        self.assertEqual(self.client.get("/securite/mot-de-passe/").status_code, 200)
        self.assertContains(self.client.get("/m/inexistant/"), "Page introuvable", status_code=404)


class Societes(Interface):
    def test_demande_d_une_societe_facturee_a_une_autre(self):
        from core.models import Societe
        from deplacements.models import Deplacement
        from finances.models import Facture
        from parc.models import Chauffeur
        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMM")
        arovy = Societe.objects.create(nom="AROVY Healthcare", sigle="AROVY")
        c = Chauffeur.objects.create(matricule="C1", nom="Rabe", numero_permis="P1", societe=arovy)
        t = timezone.now()
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=8),
                                              lieu_depart="Tana", destination="Antsirabe", motif="Mission",
                                              vehicule_demande=self.v, chauffeur=c, societe=imm, societe_facturee=arovy, statut="reservee")
        Deplacement.objects.create(demande=d, vehicule=self.v, chauffeur=c, depart_reel=t, km_depart=0, km_retour=340,
                                   retour_reel=t + timedelta(hours=8))
        d.refresh_from_db()
        r = self.client.post(f"/m/demandes/{d.pk}/action/preparer_facture/")
        f = Facture.objects.get(demande=d)
        self.assertRedirects(r, f"/m/factures/{f.pk}/", fetch_redirect_response=False)
        self.assertEqual((f.societe_emettrice, f.societe_cliente, f.total), (imm, arovy, Decimal("1700000")))
        self.client.post(f"/m/factures/{f.pk}/action/valider_facture/")
        f.refresh_from_db()
        self.assertTrue(f.numero.startswith("FAC-IMM-"))
        page = self.client.get(f"/factures/{f.pk}/imprimer/")
        self.assertContains(page, "AROVY Healthcare")
        self.assertContains(page, "Un million sept cent mille ariary")
        self.assertEqual(self.client.get("/m/societes/").status_code, 200)
        self.assertContains(self.client.get(f"/m/vehicules/?societe={imm.pk}"), "0 élément")

    def test_facture_sans_destinataire_refusee(self):
        r = self.client.post("/m/factures/nouveau/", {"date": "2026-12-04", "remise": "0", "l0-TOTAL_FORMS": "0",
                                                       "l0-INITIAL_FORMS": "0", "l0-MIN_NUM_FORMS": "0", "l0-MAX_NUM_FORMS": "1000"})
        self.assertContains(r, "Choisissez la société facturée")


class WhatsApp(Interface):
    def test_analyse_message_whatsapp(self):
        import datetime as dt

        from django.utils import timezone

        from core.models import Societe
        from interface.whatsapp import analyser

        Societe.objects.get_or_create(sigle="AROVY", defaults={"nom": "AROVY Healthcare"})
        lundi = timezone.make_aware(dt.datetime(2026, 12, 7, 10, 0))
        init, compris, manque = analyser("Bonjour, demain 8h Tana → Antsirabe, 3 personnes pour AROVY, retour 17h. Merci", lundi)
        self.assertEqual(init["lieu_depart"], "Antananarivo")
        self.assertEqual(init["destination"], "Antsirabe")
        self.assertEqual(init["depart_prevu"], "2026-12-08T08:00")
        self.assertEqual(init["retour_prevu"], "2026-12-08T17:00")
        self.assertEqual(init["nb_passagers"], 3)
        self.assertEqual(Societe.objects.get(pk=init["societe"]).sigle, "AROVY")
        self.assertEqual(manque, [])
        init, _, _ = analyser("URGENT rahampitso 14h30 de Ivato à Toamasina avec le Hilux 1234 TBA, 2 olona, 3 jours", lundi)
        self.assertEqual((init["lieu_depart"], init["destination"]), ("Ivato", "Toamasina"))
        self.assertEqual(init["type_course"], "urgence")
        self.assertEqual(init["depart_prevu"], "2026-12-08T14:30")
        self.assertEqual(init["retour_prevu"], "2026-12-11T17:00")
        self.assertEqual(init["vehicule_demande"], self.v.pk)
        self.assertEqual(init["nb_passagers"], 2)
        init, _, _ = analyser("Le 15/12 vers Mahajanga, départ de Tana à 6h", lundi)
        self.assertEqual((init["lieu_depart"], init["destination"], init["depart_prevu"]), ("Antananarivo", "Mahajanga", "2026-12-15T06:00"))
        _, _, manque = analyser("bonjour il me faut une voiture", lundi)
        self.assertIn("la destination", manque)

    def test_page_whatsapp_remplit_le_formulaire(self):
        self.assertContains(self.client.get("/m/demandes/"), "Créer depuis WhatsApp")
        r = self.client.post("/whatsapp/", {"message": "demain 9h Tana -> Antsirabe 4 personnes", "expediteur": "Hery"}, follow=True)
        self.assertContains(r, 'value="Antsirabe"')
        self.assertContains(r, "Compris dans le message")
        self.assertContains(r, "Envoyé par : Hery")


class ChoixVehiculeMoto(Interface):
    def test_choix_vehicule_ou_moto(self):
        from maintenance.models import Entretien, TypeEntretien

        moto_cat = CategorieVehicule.objects.create(nom="Moto")
        moto = Vehicule.objects.create(code="M1", marque="Yamaha", modele="DT", categorie=moto_cat, immatriculation="1111 TAB",
                                       type_carburant=TypeCarburant.objects.get(nom="Essence"), capacite_reservoir=12)
        t = TypeEntretien.objects.get(nom="Vidange")
        Entretien.objects.create(vehicule=moto, type_entretien=t)
        Entretien.objects.create(vehicule=self.v, type_entretien=t)
        r = self.client.get("/m/entretiens/")
        self.assertContains(r, "choix-engin")
        self.assertContains(r, "1111 TAB")
        self.assertContains(r, "1234 TBA")
        r = self.client.get("/m/entretiens/?engin=moto")
        self.assertContains(r, "1111 TAB")
        self.assertNotContains(r, "1234 TBA")
        self.assertContains(r, "?engin=moto")
        r = self.client.get("/m/entretiens/?engin=voiture")
        self.assertNotContains(r, "1111 TAB")
        self.assertContains(r, "1234 TBA")
        r = self.client.get("/m/entretiens/nouveau/?engin=moto")
        self.assertContains(r, "(moto)")
        self.assertContains(r, "1111 TAB")
        self.assertNotContains(r, "1234 TBA")
        self.assertNotContains(self.client.get("/m/vehicules/"), "choix-engin")
        self.assertEqual(self.client.get("/m/entretiens/exporter-pdf/?engin=moto").status_code, 200)


class EtatCarburant(TestCase):
    def setUp(self):
        call_command("init_fleet", verbosity=0)
        self.u = avec_question(User.objects.create_superuser("adm", password="Parc-Auto-2026!"))
        self.client.force_login(self.u)

    def test_etat_carburant_excel(self):
        import datetime as dt
        import io

        from django.utils import timezone
        from openpyxl import load_workbook

        from carburant.models import CarteCarburant
        from carburant.services import enregistrer_transaction
        from core.models import Societe

        imm, _ = Societe.objects.get_or_create(sigle="IMM", defaults={"nom": "Institut Médical de Madagascar"})
        cat = CategorieVehicule.objects.create(nom="4x4")
        v = Vehicule.objects.create(marque="Mitsubishi", modele="L200", categorie=cat, immatriculation="5548 TBF",
                                    type_carburant=TypeCarburant.objects.get(nom="Gasoil"), capacite_reservoir=75)
        c1 = CarteCarburant.objects.create(numero="7310001", fournisseur="Total", societe=imm, vehicule=v,
                                           solde_initial=100000, montant_recharge_habituel=1200000)
        CarteCarburant.objects.create(numero="7310002", fournisseur="TOTAL", societe=imm, porteur="MOTO",
                                      solde_initial=855737.61, montant_recharge_habituel=1500000)
        CarteCarburant.objects.create(numero="7310003", fournisseur="TOTAL", societe=imm, porteur="Mme RAMAROSON",
                                      montant_recharge_habituel=450000)
        enregistrer_transaction(c1, "consommation", 13225.61, self.u, date=timezone.make_aware(dt.datetime(2026, 12, 5, 9)))
        r = self.client.get("/etat-carburant/?jour=2026-12-09&mois=2026-12")
        self.assertContains(r, "CARBURANT CARTE TOTAL IMM  DECEMBRE 2026")
        self.assertContains(r, "TROIS MILLIONS CENT CINQUANTE MILLE ARIARY")
        r = self.client.post("/etat-carburant/", {"jour": "2026-12-09", "mois": "2026-12", "recharge_%d" % c1.pk: "1 300 000",
                                                  "ordre_TOTAL": "TotalEnergies Marketing Madagasikara SA"})
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content))["TOTAL IMM"]
        valeurs = [[c.value for c in row] for row in ws.iter_rows()]
        plat = [x for row in valeurs for x in row if x is not None]
        self.assertIn("CARBURANT CARTE TOTAL IMM  DECEMBRE 2026", plat)
        self.assertIn("09/12/2026", plat)
        ligne_l200 = next(row for row in valeurs if row[0] == "5548 TBF")
        self.assertEqual((ligne_l200[1], ligne_l200[2]), ("L200", 86774.39))
        self.assertTrue(any(row[1] == "MOTO" and row[0] in (None, "") for row in valeurs))
        self.assertTrue(any(row[0] == "Mme RAMAROSON" for row in valeurs))
        self.assertTrue(any(isinstance(x, str) and x.startswith("=SUM(D") for x in plat))
        cheque = next(x for x in plat if isinstance(x, str) and x.startswith("Chèque"))
        self.assertIn("TotalEnergies Marketing Madagasikara SA", cheque)
        self.assertIn("TROIS MILLIONS DEUX CENT CINQUANTE MILLE ARIARY", cheque)
        c1.refresh_from_db()
        self.assertEqual(c1.montant_recharge_habituel, 1200000)   # non retenu sans la case cochée


class DossierParc(TestCase):
    def setUp(self):
        call_command("init_fleet", verbosity=0)
        self.u = avec_question(User.objects.create_superuser("adm2", password="Parc-Auto-2026!"))
        self.client.force_login(self.u)

    def test_dossier_complet_et_fiche_de_suivi(self):
        import datetime as dt
        import io

        from openpyxl import load_workbook

        from core.models import Prestataire, Societe
        from maintenance.models import Entretien, PoliceAssurance, TypeEntretien
        from parc.models import Chauffeur

        imm, _ = Societe.objects.get_or_create(sigle="IMM", defaults={"nom": "IMM"})
        cat = CategorieVehicule.objects.create(nom="Voiture")
        moto = CategorieVehicule.objects.create(nom="Moto")
        ch = Chauffeur.objects.create(nom="SYLVAIN", societe=imm, telephone="034 39 395 30", fonction="DIRECTION")
        Chauffeur.objects.create(nom="JONATHAN", societe=imm, fonction="Mécanicien")
        v = Vehicule.objects.create(marque="Mitsubishi", modele="L200", categorie=cat, immatriculation="5548 TBF", societe=imm,
                                    type_carburant=TypeCarburant.objects.get(nom="Gasoil"), capacite_reservoir=75,
                                    chauffeur_principal=ch, statut="immobilise")
        Vehicule.objects.create(marque="Honda", modele="Ace 125", categorie=moto, immatriculation="4407 WWT", societe=imm,
                                type_carburant=TypeCarburant.objects.get(nom="Essence"), capacite_reservoir=12)
        Entretien.objects.create(vehicule=v, type_entretien=TypeEntretien.objects.get(nom="Vidange"),
                                 description="Remplacement 4 pneus", garage="BAMADA", cout_pieces=200000)
        PoliceAssurance.objects.create(vehicule=v, compagnie="Sanlam", numero_police="P1", couverture="TR",
                                       date_debut=dt.date(2026, 1, 7), date_expiration=dt.date(2027, 1, 6))
        Prestataire.objects.create(nom="TOTAL", type_prestation="carburant", contacts="Mlle FANILO : 032 07 405 80\nMr MAMITIANA",
                                   lieu="Ankorondrano")
        self.assertContains(self.client.get("/dossier-parc/"), "VEHICULE ET ETAT")
        r = self.client.post("/dossier-parc/", {"jour": "2026-12-09", "mois": "2026-12"})
        wb = load_workbook(io.BytesIO(r.content))
        self.assertEqual(wb.sheetnames, ["VEHICULE ET ETAT", "CHAUFFEUR ET COURSIER", "COURSES CONSORTIUM", "ETAT CARBURANT",
                                         "CARTES", "SANLAM", "SANS ASSURANCE", "COLLABORATEURS"])
        tout = lambda ws: [c.value for row in ws.iter_rows() for c in row if c.value is not None]
        ve = tout(wb["VEHICULE ET ETAT"])
        for attendu in ["IMM", "L200", "5548 TBF", "SYLVAIN", "HS", "Remplacement 4 pneus", "BAMADA", "MOTO", "TOTAL MOTOS :"]:
            self.assertIn(attendu, ve)
        ch_v = tout(wb["CHAUFFEUR ET COURSIER"])
        self.assertIn("Chauffeur IMM", ch_v)
        self.assertIn("Mécanicien IMM", ch_v)
        self.assertIn(dt.datetime(2027, 1, 6), tout(wb["SANLAM"]))
        self.assertIn("Mr MAMITIANA", tout(wb["COLLABORATEURS"]))
        r = self.client.get(f"/vehicules/{v.pk}/fiche-suivi/")
        fs = tout(load_workbook(io.BytesIO(r.content)).active)
        self.assertIn("SUIVI ENTRETIEN", fs)
        self.assertIn("BAMADA", fs)
        self.assertContains(self.client.get(f"/m/vehicules/{v.pk}/"), "Fiche de suivi Excel")


class DemandesClient(Interface):
    def test_nature_curatif_et_synonymes(self):
        from interface.champs import ChoixTexte
        from maintenance.models import Entretien

        f = ChoixTexte(choices=Entretien.NATURES)
        for texte in ["Entretien curatif", "curatif", "Entretien correctif", "réparation", "Curatif"]:
            self.assertEqual(f.clean(texte), "correctif")
        self.assertEqual(f.clean("préventif"), "preventif")
        u = ChoixTexte(choices=Entretien.URGENCES)
        self.assertEqual(u.clean("urgent"), "haute")
        self.assertEqual(u.clean("Critique"), "critique")
        self.assertIn("Entretien curatif", dict(Entretien.NATURES).values())

    def test_export_fiche_entretien_excel_et_pdf(self):
        import io

        from openpyxl import load_workbook

        from maintenance.models import Entretien, TypeEntretien

        e = Entretien.objects.create(vehicule=self.v, type_entretien=TypeEntretien.objects.get(nom="Vidange"), nature="correctif",
                                     description="replacement: -Pompe -filtre à essence -bougie", garage="campus", cout_pieces=150000)
        page = self.client.get(f"/m/entretiens/{e.pk}/")
        self.assertContains(page, f"/m/entretiens/{e.pk}/excel/")
        self.assertContains(page, f"/m/entretiens/{e.pk}/pdf/")
        r = self.client.get(f"/m/entretiens/{e.pk}/excel/")
        valeurs = [c.value for row in load_workbook(io.BytesIO(r.content)).active.iter_rows() for c in row if c.value]
        self.assertIn("Entretien curatif", valeurs)
        self.assertTrue(any("filtre à essence" in str(v) for v in valeurs))
        self.assertIn("campus", valeurs)
        r = self.client.get(f"/m/entretiens/{e.pk}/pdf/")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_facture_automatique_apres_la_course(self):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory

        from core.models import Societe
        from deplacements.models import Deplacement
        from finances.models import Facture
        from interface.views import _facture_auto
        from parc.models import Chauffeur

        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMM")
        mmt = Societe.objects.create(nom="Madagascar Medical Technology", sigle="MMT2")
        c = Chauffeur.objects.create(matricule="C9", nom="Rabe", numero_permis="P9", societe=imm)
        t = timezone.now()

        def course(**kw):
            d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=8),
                                                  lieu_depart="Tana", destination="Antsirabe", motif="Mission",
                                                  vehicule_demande=self.v, chauffeur=c, statut="reservee", **kw)
            dep = Deplacement.objects.create(demande=d, vehicule=self.v, chauffeur=c, depart_reel=t, km_depart=0)
            dep.km_retour, dep.retour_reel = 18, t + timedelta(hours=8)
            dep.save()
            return d, dep

        d, dep = course(societe=imm, societe_facturee=mmt)
        req = RequestFactory().post("/")
        req.user = self.admin
        req.session = self.client.session
        setattr(req, "_messages", FallbackStorage(req))
        f = _facture_auto(req, dep)
        self.assertIsNotNone(f)
        self.assertEqual((f.statut, f.societe_emettrice, f.societe_cliente, f.demande), ("brouillon", imm, mmt, d))
        self.assertEqual(_facture_auto(req, dep), f)          # mise à jour, pas de doublon
        self.assertEqual(Facture.objects.filter(demande=d).count(), 1)
        d2, dep2 = course(societe=imm)                      # société facturée manquante
        self.assertIsNone(_facture_auto(req, dep2))
        self.assertTrue(any("société facturée" in str(m) for m in req._messages))
        d2.societe_facturee = mmt
        d2.save()
        r = self.client.post("/factures/automatiques/", follow=True)
        self.assertContains(r, "1 facture(s) préparée(s) automatiquement")
        self.assertEqual(Facture.objects.filter(demande=d2).count(), 1)
        self.assertContains(self.client.get("/m/factures/"), "Facturer les courses terminées")


class CourseDeBoutEnBout(Interface):
    def test_facture_des_la_demande_puis_depart_retour(self):
        from core.models import Societe
        from deplacements.models import Deplacement
        from finances.models import Facture
        from parc.models import Chauffeur

        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMM")
        mmt = Societe.objects.create(nom="Madagascar Medical Technology", sigle="MMTX")
        c = Chauffeur.objects.create(matricule="C7", nom="Rakoto", numero_permis="P7", societe=imm)
        t = timezone.now() + timedelta(days=1)
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=8),
                                              lieu_depart="Tana", destination="Antsirabe", motif="Mission", distance_estimee=170,
                                              vehicule_demande=self.v, chauffeur=c, societe=imm, societe_facturee=mmt, statut="approuvee")
        from interface.actions import facture_estimee
        fe = facture_estimee(d, self.admin)
        self.assertEqual((fe.statut, fe.total), ("brouillon", Decimal("850000")))
        page = self.client.get(f"/m/demandes/{d.pk}/")
        self.assertContains(page, "Suivi de la course")
        self.assertContains(page, "Enregistrer le départ")
        self.assertContains(page, "Voir la facture")
        r = self.client.post(f"/demandes/{d.pk}/depart/", {"depart_reel": t.strftime("%Y-%m-%dT%H:%M"), "km_depart": "1000"})
        self.assertRedirects(r, f"/m/demandes/{d.pk}/", fetch_redirect_response=False)
        self.assertContains(self.client.get(f"/m/demandes/{d.pk}/"), "Enregistrer le retour (km)")
        r = self.client.post(f"/demandes/{d.pk}/retour/", {"retour_reel": (t + timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M"),
                                                           "km_retour": "900"})
        self.assertContains(r, "inférieur")                       # km retour < km départ : refusé, en rouge
        r = self.client.post(f"/demandes/{d.pk}/retour/", {"retour_reel": (t + timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M"),
                                                           "km_retour": "1180", "frais_supplementaires": "20000"})
        fe.refresh_from_db()
        self.assertRedirects(r, f"/m/factures/{fe.pk}/", fetch_redirect_response=False)
        self.assertEqual(Facture.objects.filter(demande=d).count(), 1)
        self.assertEqual(fe.total, Decimal("920000"))             # 180 km × 5 000 + 20 000 de frais
        self.assertTrue(fe.lignes.filter(deplacement__isnull=False).exists())
        self.assertEqual(Deplacement.objects.get(demande=d).statut, "retour")

    def test_raccourcis_whatsapp_et_facturation(self):
        self.assertContains(self.client.get("/"), "Demande depuis WhatsApp")
        self.assertContains(self.client.get("/"), "/m/factures/")
        self.assertContains(self.client.get("/m/demandes/nouveau/"), "La demande est arrivée par WhatsApp")
        self.assertContains(self.client.get("/m/demandes/"), "Créer depuis WhatsApp")


class FactureAncienneDemande(Interface):
    def test_facture_creee_a_l_ouverture_d_une_ancienne_demande(self):
        from core.models import Societe
        from finances.models import Facture

        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMMQ")
        t = timezone.now() + timedelta(days=1)
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=7),
                                              lieu_depart="Anjanahary", destination="IMM Anosy", motif="EEG", distance_estimee=12,
                                              tarif_km=4000, vehicule_demande=self.v, societe=imm, societe_facturee=imm, statut="reservee")
        self.assertFalse(Facture.objects.filter(demande=d).exists())
        page = self.client.get(f"/m/demandes/{d.pk}/")
        f = Facture.objects.get(demande=d)
        self.assertEqual((f.statut, f.total), ("brouillon", Decimal("48000")))
        self.assertContains(page, "Voir la facture")
        self.client.get(f"/m/demandes/{d.pk}/")
        self.assertEqual(Facture.objects.filter(demande=d).count(), 1)


class FacturesTableauDeBord(Interface):
    def test_factures_visibles_sur_le_tableau_de_bord(self):
        from core.models import Societe
        from interface.actions import facture_estimee

        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMMD")
        t = timezone.now() + timedelta(days=1)
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=7),
                                              lieu_depart="Anjanahary", destination="IMM Anosy", motif="EEG", distance_estimee=12,
                                              tarif_km=4000, vehicule_demande=self.v, societe=imm, societe_facturee=imm, statut="reservee")
        facture_estimee(d, self.admin)
        page = self.client.get("/")
        self.assertContains(page, "Facturation")
        self.assertContains(page, d.numero)
        self.assertContains(page, "Brouillon n°")
        self.assertContains(page, "à valider")
        self.assertContains(page, "1 facture à valider")


class TarifDeLaDemande(Interface):
    def test_tarif_de_la_demande_utilise_pour_la_course(self):
        from core.models import Societe
        from deplacements.models import Deplacement
        from parc.models import Chauffeur

        self.v.tarif_km = None
        self.v.save()
        self.cat.tarif_km = 0
        self.cat.save()
        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMMT")
        c = Chauffeur.objects.create(matricule="C5", nom="Rakoto", numero_permis="P5", societe=imm)
        t = timezone.now()
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=7),
                                              lieu_depart="A", destination="B", motif="EEG", distance_estimee=12, tarif_km=4000,
                                              vehicule_demande=self.v, chauffeur=c, societe=imm, societe_facturee=imm, statut="reservee")
        dep = Deplacement.objects.create(demande=d, vehicule=self.v, chauffeur=c, depart_reel=t, km_depart=100)
        dep.km_retour = 112
        dep.save()
        self.assertEqual((dep.tarif_km_applique, dep.cout), (Decimal("4000"), Decimal("48000")))


class CaisseEtEncaissement(Interface):
    def test_caisse_synchronisee_avec_factures_et_depenses(self):
        import datetime as dt

        from carburant.models import CarteCarburant, DemandeRechargement
        from core.models import Societe
        from finances.models import (CategorieDepense, Depense, Facture, LigneFacture, ModePaiement, MouvementCaisse,
                                     Paiement)

        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMMC")
        mmt = Societe.objects.create(nom="Madagascar Medical Technology", sigle="MMTC")
        f = Facture.objects.create(societe_emettrice=mmt, societe_cliente=imm)
        LigneFacture.objects.create(facture=f, description="Course", quantite=203, prix_unitaire=4000)
        f.recalculer()
        f.save()
        self.assertContains(self.client.get("/m/paiements/"), "Factures à encaisser")
        f.valider(self.admin)
        esp = ModePaiement.objects.get(nom="Espèces")
        self.client.post("/m/caisse-mouvements/nouveau/", {"date": "2026-12-01", "sens": "entree", "montant": "100000",
                                                           "categorie": "Solde d'ouverture", "libelle": "Ouverture", "mode": "Espèces"})
        self.assertEqual(MouvementCaisse.solde(), Decimal("100000"))
        r = self.client.post(f"/factures/{f.pk}/encaisser/", {"quoi": "avance", "date": "2026-12-10", "montant": "500000", "mode": esp.pk})
        self.assertRedirects(r, f"/m/factures/{f.pk}/", fetch_redirect_response=False)
        f.refresh_from_db()
        self.assertEqual((f.statut, f.numero), ("partielle", "FAC-MMTC-2026-00001"))
        m = MouvementCaisse.objects.get(source="paiement")
        self.assertEqual((m.sens, m.montant, m.societe, m.categorie), ("entree", Decimal("500000"), mmt, "Paiement de facture"))
        r = self.client.post(f"/factures/{f.pk}/encaisser/", {"quoi": "avance", "date": "2026-12-10", "montant": "999999", "mode": esp.pk})
        self.assertContains(r, "Une avance doit être inférieure")
        dep = Depense.objects.create(date=dt.date(2026, 12, 10), categorie=CategorieDepense.objects.first(), vehicule=self.v,
                                     montant=150000, mode_paiement=esp, fournisseur="Garage campus")
        self.assertEqual(MouvementCaisse.solde(), Decimal("450000"))
        dep.montant = 120000
        dep.save()
        self.assertEqual(MouvementCaisse.solde(), Decimal("480000"))
        carte = CarteCarburant.objects.create(numero="7310007", fournisseur="TOTAL", societe=imm, solde_initial=0)
        rec = DemandeRechargement.objects.create(carte=carte, solde_au_moment=0, seuil_minimal=0, montant_propose=200000,
                                                 montant_valide=200000, statut="effectuee")
        self.assertEqual(MouvementCaisse.solde(), Decimal("280000"))
        auto = MouvementCaisse.objects.get(source="depense")
        page = self.client.get(f"/m/caisse-mouvements/{auto.pk}/")
        self.assertNotContains(page, f"/m/caisse-mouvements/{auto.pk}/modifier/")
        with self.assertRaises(Exception):
            auto.delete()
        dep.delete()
        self.assertFalse(MouvementCaisse.objects.filter(source="depense").exists())
        p = Paiement.objects.get(facture=f)
        p.statut = "annule"
        p.save()
        self.assertFalse(MouvementCaisse.objects.filter(source="paiement").exists())
        r = self.client.get("/caisse/?du=2026-12-01&au=2026-12-31")
        self.assertContains(r, "Entrée d'argent")
        self.assertContains(r, "Sortie d'argent")
        self.assertEqual(r.context["solde"], MouvementCaisse.solde(jusquau=dt.date(2026, 12, 31)))
        self.assertEqual(self.client.get("/caisse/?du=2026-12-01&au=2026-12-31&vue=sortie").context["lignes"][0]["m"].source, "rechargement")
        for fmt, ctype in (("excel", "spreadsheetml"), ("pdf", "pdf")):
            self.assertIn(ctype, self.client.get(f"/caisse/?du=2026-12-01&au=2026-12-31&export={fmt}")["Content-Type"])
        self.assertContains(self.client.get("/m/caisse-mouvements/nouveau/?sens=sortie"), "Sortie d")
        self.assertContains(self.client.get("/"), "solde de la caisse")
        self.assertIsNotNone(rec.pk)



class AvancesEtModes(Interface):
    def test_avance_puis_solde_et_modes(self):
        from core.models import Societe
        from finances.models import Facture, LigneFacture, ModePaiement, MouvementCaisse, Paiement

        for nom in ["MVola", "Orange Money", "Airtel Money", "Chèque", "Espèces"]:
            self.assertTrue(ModePaiement.objects.filter(nom=nom).exists(), nom)
        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMMA")
        f = Facture.objects.create(societe_emettrice=imm, client=None, societe_cliente=imm)
        LigneFacture.objects.create(facture=f, description="Course", quantite=100, prix_unitaire=4000)
        f.recalculer()
        f.save()
        mvola = ModePaiement.objects.get(nom="MVola")
        page = self.client.get(f"/factures/{f.pk}/encaisser/")
        self.assertContains(page, "Il paie une avance")
        self.assertContains(page, "MVola")
        # avance trop grosse refusée
        r = self.client.post(f"/factures/{f.pk}/encaisser/", {"quoi": "avance", "date": "2026-12-10", "montant": "400000", "mode": mvola.pk})
        self.assertContains(r, "Une avance doit être inférieure")
        # avance sur le brouillon : la facture reste en brouillon
        self.client.post(f"/factures/{f.pk}/encaisser/", {"quoi": "avance", "date": "2026-12-10", "montant": "150000", "mode": mvola.pk,
                                                          "reference_externe": "MV123456", "payeur": "Dr Vero"})
        f.refresh_from_db()
        self.assertEqual((f.statut, f.montant_paye, f.reste_a_payer), ("brouillon", Decimal("150000"), Decimal("250000")))
        p1 = Paiement.objects.get(facture=f)
        self.assertEqual((p1.nature, p1.reference_externe, p1.payeur), ("avance", "MV123456", "Dr Vero"))
        self.assertIn("Avance", MouvementCaisse.objects.get(source="paiement").libelle)
        # le reste : la facture est validée et payée
        cheque = ModePaiement.objects.get(nom="Chèque")
        self.client.post(f"/factures/{f.pk}/encaisser/", {"quoi": "tout", "date": "2026-12-12", "montant": "1", "mode": cheque.pk,
                                                          "reference_externe": "CHQ 0042"})
        f.refresh_from_db()
        self.assertEqual((f.statut, f.montant_paye), ("payee", Decimal("400000")))
        self.assertTrue(f.numero)
        self.assertEqual(Paiement.objects.filter(facture=f).order_by("pk").last().nature, "solde")
        self.assertEqual(MouvementCaisse.solde(), Decimal("400000"))
        fiche = self.client.get(f"/m/factures/{f.pk}/")
        self.assertContains(fiche, "Paiements reçus")
        self.assertContains(fiche, "Tout est payé")
        # paiement total en une fois
        f2 = Facture.objects.create(societe_emettrice=imm, societe_cliente=imm)
        LigneFacture.objects.create(facture=f2, description="Course", quantite=10, prix_unitaire=4000)
        f2.recalculer()
        f2.save()
        self.client.post(f"/factures/{f2.pk}/encaisser/", {"quoi": "tout", "date": "2026-12-12", "mode": ModePaiement.objects.get(nom="Espèces").pk})
        f2.refresh_from_db()
        self.assertEqual((f2.statut, Paiement.objects.get(facture=f2).nature), ("payee", "total"))


class DemandesDuTelephone(Interface):
    """Plein rapide, recharge validée, odomètre cohérent, demandes des employés validées par l'admin."""

    def _base(self):
        from core.models import Societe
        from parc.models import Chauffeur
        from carburant.models import CarteCarburant

        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMM")
        c = Chauffeur.objects.create(matricule="C9", nom="Rabe", prenom="Jean", numero_permis="P9", societe=imm)
        Vehicule.objects.filter(pk=self.v.pk).update(chauffeur_principal=c, km_actuel=5000)
        self.v.refresh_from_db()
        carte = CarteCarburant.objects.create(numero="7319999", fournisseur="Total", societe=imm, vehicule=self.v, solde_initial=500000)
        return imm, c, carte

    def test_nouveau_plein_prerempli(self):
        from carburant.models import Ravitaillement

        imm, c, carte = self._base()
        self.assertContains(self.client.get("/"), "Nouveau plein")
        self.assertContains(self.client.get("/plein/"), "1234 TBA")
        r = self.client.get(f"/plein/?vehicule={self.v.pk}")
        self.assertRedirects(r, f"/m/ravitaillements/nouveau/?vehicule={self.v.pk}", fetch_redirect_response=False)
        f = self.client.get(r["Location"]).context["form"]
        self.assertEqual(int(f.initial["kilometrage"]), 5000)
        self.assertEqual(int(f.initial["chauffeur"]), c.pk)
        rav = Ravitaillement.objects.create(vehicule=self.v, date=timezone.now(), quantite_litres=40, prix_litre=5000,
                                            kilometrage=5300, type_carburant=self.v.type_carburant)
        self.assertEqual((rav.chauffeur, rav.carte, rav.nom_personne), (c, carte, "Rabe Jean"))
        self.assertContains(self.client.get(f"/m/ravitaillements/{rav.pk}/"), "Pas de photo du ticket")

    def test_recharge_validee_avant_sortie_de_caisse(self):
        from carburant.models import DemandeRechargement
        from finances.models import MouvementCaisse

        imm, c, carte = self._base()
        r = self.client.get(f"/m/cartes/{carte.pk}/")
        self.assertContains(r, "Demander une recharge")
        # le solde ne se change plus à la main
        carte.solde_initial = 9000000
        with self.assertRaises(ValidationError):
            carte.full_clean()
        # un employé demande, il ne peut pas approuver
        u = avec_question(User.objects.create_user("compta", password="Parc-Auto-2026!"))
        u.groups.add(Group.objects.get(name="Gestionnaire du parc"))
        d = DemandeRechargement.objects.create(carte=carte, montant_propose=300000)
        self.assertEqual(d.solde_au_moment, 500000)
        self.client.force_login(u)
        self.client.post(f"/m/rechargements/{d.pk}/action/soumettre_recharge/")
        d.refresh_from_db()
        self.assertEqual(d.statut, "en_attente")
        self.client.post(f"/m/rechargements/{d.pk}/action/approuver_recharge/")
        d.refresh_from_db()
        self.assertEqual(d.statut, "en_attente")                       # refusé : il faut l'administrateur
        self.assertFalse(MouvementCaisse.objects.filter(source="rechargement").exists())
        self.client.force_login(self.admin)
        self.assertContains(self.client.get("/"), "recharge de carte à valider")
        self.client.post(f"/m/rechargements/{d.pk}/action/approuver_recharge/")
        self.client.post(f"/m/rechargements/{d.pk}/action/confirmer_recharge/")
        d.refresh_from_db()
        carte.refresh_from_db()
        self.assertEqual((d.statut, carte.solde_actuel), ("effectuee", 800000))
        self.assertTrue(MouvementCaisse.objects.filter(source="rechargement", sens="sortie", montant=300000).exists())

    def test_odometre_coherent(self):
        imm, c, carte = self._base()
        t = timezone.now() + timedelta(days=1)
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=8),
                                              lieu_depart="Tana", destination="Ivato", motif="Mission", distance_estimee=20,
                                              vehicule_demande=self.v, chauffeur=c, societe=imm, statut="approuvee")
        h = t.strftime("%Y-%m-%dT%H:%M")
        r = self.client.post(f"/demandes/{d.pk}/depart/", {"depart_reel": h, "km_depart": "4000"})
        self.assertContains(r, "dernier kilométrage connu")
        self.assertContains(r, "Odomètre au départ")
        self.client.post(f"/demandes/{d.pk}/depart/", {"depart_reel": h, "km_depart": "5000"})
        rt = (t + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M")
        r = self.client.post(f"/demandes/{d.pk}/retour/", {"retour_reel": rt, "km_retour": "5200"})
        self.assertContains(r, "plus du double")
        r = self.client.post(f"/demandes/{d.pk}/retour/", {"retour_reel": rt, "km_retour": "5200", "confirmer_km": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Deplacement.objects.get(demande=d).distance_reelle, 200)

    def test_employe_demande_admin_valide(self):
        u = avec_question(User.objects.create_user("employe", password="Parc-Auto-2026!"))
        u.groups.add(Group.objects.get(name="Demandeur"))
        autre = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=timezone.now() + timedelta(days=2),
                                                  retour_prevu=timezone.now() + timedelta(days=2, hours=2),
                                                  lieu_depart="A", destination="B", motif="Admin")
        self.client.force_login(u)
        self.assertEqual(self.client.get("/whatsapp/").status_code, 200)
        t = (timezone.localtime() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        f = (timezone.localtime() + timedelta(days=1, hours=3)).strftime("%Y-%m-%dT%H:%M")
        r = self.client.post("/m/demandes/nouveau/", {"demandeur": u.pk, "type_course": "planifiee", "depart_prevu": t,
                                                      "retour_prevu": f, "lieu_depart": "IMM Anosy", "destination": "Ivandry",
                                                      "motif": "Course", "nb_passagers": 1,
                                                      "l0-TOTAL_FORMS": 0, "l0-INITIAL_FORMS": 0})
        self.assertEqual(r.status_code, 302)
        d = DemandeDeplacement.objects.get(demandeur=u)
        self.assertEqual(d.statut, "en_attente")                       # envoyée tout de suite à l'admin
        self.assertTrue(Notification.objects.filter(destinataire=self.admin).exists())
        self.client.post(f"/m/demandes/{d.pk}/action/approuver_demande/")
        d.refresh_from_db()
        self.assertEqual(d.statut, "en_attente")                       # l'employé ne peut pas s'auto-valider
        self.assertNotContains(self.client.get("/m/demandes/"), autre.numero)   # ne voit que ses demandes
        self.assertEqual(self.client.get(f"/m/demandes/{autre.pk}/").status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get("/"), "demande de déplacement à valider")
        self.client.post(f"/m/demandes/{d.pk}/action/approuver_demande/")
        d.refresh_from_db()
        self.assertEqual(d.statut, "approuvee")


class KilometrageCaptureGPS(Interface):
    """Texte lu (OCR) sur une capture du logiciel GPS → véhicules et odomètres, contrôlés puis enregistrés."""
    LISTE = ("Traceurs Événements Adresses Historique\nIMM 1234 TBA Hilux En mouvement Odomètre 87 148 km\n"
             "AROVY 5548TBF L200 Arrêté Odomètre 123456 km\n\nMoto 0123 TAB Hors ligne Odomètre 15 980 km\n")
    FICHE = "5548 TBF\n\nVitesse\nMoteur\nOdomètre\n\nDernière position\n\n0 km/h\nArrêté\n123 900 km\n\nAntananarivo\n"

    def _base(self):
        gas = TypeCarburant.objects.get(nom="Gasoil")
        self.v2 = Vehicule.objects.create(code="V9", marque="Mitsubishi", modele="L200", categorie=self.cat, immatriculation="5548 TBF",
                                          type_carburant=gas, capacite_reservoir=75, km_initial=120000)
        Vehicule.objects.filter(pk=self.v.pk).update(km_actuel=87000)
        self.v.refresh_from_db()

    def test_lecture_liste_et_fiche(self):
        from .gps_capture import analyser_texte, kms_de

        self._base()
        r = {x["vehicule"].immatriculation: x["km"] for x in analyser_texte(self.LISTE)}
        self.assertEqual(r, {"1234 TBA": 87148, "5548 TBF": 123456})
        r = analyser_texte(self.FICHE)
        self.assertEqual([(x["vehicule"].immatriculation, x["km"]) for x in r], [("5548 TBF", 123900)])
        self.assertEqual(kms_de("Odometer: 125000 m"), [125])            # odomètre converti en kilomètres
        self.assertEqual(kms_de("54 000 mi"), [86905])
        self.assertEqual(kms_de("Odomètre 87 I48 km"), [87148])          # erreur de lecture corrigée

    def test_vraie_capture_m_tec(self):
        """Texte réellement lu sur une capture du logiciel M-TEC du client (liste + panneau « Donnée »)."""
        from .gps_capture import analyser_texte

        gas = TypeCarburant.objects.get(nom="Gasoil")
        for i, imm in enumerate(["5676 TBM", "5681 TBM", "6455 TBN", "6456 TBN", "8307 TBC", "8857 TBR"]):
            Vehicule.objects.create(code=f"M{i}", marque="X", modele="Y", categorie=self.cat, immatriculation=imm,
                                    type_carburant=gas, capacite_reservoir=60)
        r = [(x["vehicule"].immatriculation, x["km"]) for x in analyser_texte(TEXTE_M_TEC)]
        self.assertEqual(r, [("6456 TBN", 87148)])                       # pas de faux km (vitesses km/h ignorées)

    def test_page_analyse_enregistrement(self):
        from deplacements.models import ReleveKilometrage

        self._base()
        self.assertContains(self.client.get("/gps-capture/"), "Choisir des images")
        self.assertContains(self.client.get("/"), "Km depuis capture GPS")
        d = self.client.post("/gps-capture/analyser/", data=json.dumps({"texte": self.LISTE}), content_type="application/json").json()
        l = {x["immatriculation"]: x for x in d["lignes"]}
        self.assertEqual((l["1234 TBA"]["parcourus"], l["1234 TBA"]["alerte"]), (148, ""))
        r = self.client.post("/gps-capture/enregistrer/", {"vehicule": [self.v.pk, self.v2.pk], "garder_0": "on", "km_0": "87 148",
                                                           "garder_1": "on", "km_1": "100"})
        self.assertRedirects(r, "/gps-capture/", fetch_redirect_response=False)
        self.v.refresh_from_db(); self.v2.refresh_from_db()
        self.assertEqual((self.v.km_actuel, self.v2.km_actuel), (87148, 120000))   # 100 km < connu : refusé
        self.assertEqual(ReleveKilometrage.objects.filter(source="gps").count(), 1)
        d = self.client.post("/gps-capture/analyser/", data=json.dumps({"texte": "1234 TBA 99000 km"}), content_type="application/json").json()
        self.assertIn("jour", d["lignes"][0]["alerte"])                          # saut énorme signalé
        u = avec_question(User.objects.create_user("demandeur2", password="Parc-Auto-2026!"))
        u.groups.add(Group.objects.get(name="Demandeur"))
        self.client.force_login(u)
        self.assertEqual(self.client.get("/gps-capture/").status_code, 403)

    def test_course_facture_et_carburant(self):
        """Le km GPS clôture la course en cours : km parcourus, argent à gagner, facture ; carburant consommé estimé."""
        from core.models import Societe
        from finances.models import Facture
        from parc.models import Chauffeur

        imm = Societe.objects.create(nom="Institut Médical de Madagascar", sigle="IMM")
        mmt = Societe.objects.create(nom="Madagascar Medical Technology", sigle="MMTX")
        c = Chauffeur.objects.create(matricule="C8", nom="Rakoto", numero_permis="P8", societe=imm)
        Vehicule.objects.filter(pk=self.v.pk).update(km_actuel=87000, conso_moyenne=10, cout_km_carburant=500)
        self.v.refresh_from_db()
        t = timezone.now() - timedelta(hours=5)
        d = DemandeDeplacement.objects.create(demandeur=self.admin, depart_prevu=t, retour_prevu=t + timedelta(hours=8),
                                              lieu_depart="Tana", destination="Antsirabe", motif="Mission", distance_estimee=170,
                                              vehicule_demande=self.v, chauffeur=c, societe=imm, societe_facturee=mmt, statut="approuvee")
        self.client.post(f"/demandes/{d.pk}/depart/", {"depart_reel": timezone.localtime(t).strftime("%Y-%m-%dT%H:%M"), "km_depart": "87000"})
        rep = self.client.post("/gps-capture/analyser/", data=json.dumps({"texte": "Immatriculation 1234TBA\nOdomètre 87180 km"}),
                               content_type="application/json").json()["lignes"][0]
        self.assertEqual((rep["course"]["distance"], rep["course"]["montant"]), (180, 900000.0))   # 180 km × 5 000 Ar
        self.assertEqual((rep["carburant"]["litres"], rep["carburant"]["ar"]), (18.0, 90000.0))   # 10 L/100 km ; 500 Ar/km
        self.client.post("/gps-capture/enregistrer/", {"vehicule": [self.v.pk], "garder_0": "on", "km_0": "87180", "cloturer_0": "on"})
        dep = Deplacement.objects.get(demande=d)
        self.assertEqual((dep.statut, dep.km_retour, dep.cout), ("retour", 87180, Decimal("900000")))
        self.assertEqual(Facture.objects.get(demande=d).total, Decimal("900000"))
        self.v.refresh_from_db()
        self.assertEqual(self.v.km_actuel, 87180)



def _image(largeur=3000, hauteur=2000, fmt="PNG"):
    from io import BytesIO

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    b = BytesIO()
    Image.new("RGB", (largeur, hauteur), (180, 40, 40)).save(b, fmt)
    return SimpleUploadedFile(f"photo.{fmt.lower()}", b.getvalue(), content_type=f"image/{fmt.lower()}")


class VignettePhotosPlanning(Interface):
    """Vignette facultative, photos d'entretien compressées / export / import / évacuation, planning des chauffeurs."""

    def setUp(self):
        super().setUp()
        import shutil
        import tempfile

        from django.test import override_settings

        self._media = tempfile.mkdtemp()
        self._ov = override_settings(MEDIA_ROOT=self._media)
        self._ov.enable()
        self.addCleanup(self._ov.disable)
        self.addCleanup(shutil.rmtree, self._media, True)

    def test_vignette_facultative(self):
        self.assertContains(self.client.get(f"/m/vehicules/{self.v.pk}/modifier/"), "de vignette")
        Vehicule.objects.filter(pk=self.v.pk).update(numero_vignette="VG-2026-00123")
        self.assertContains(self.client.get("/m/vehicules/?q=VG-2026-00123"), "1234 TBA")

    def _entretien(self):
        from maintenance.models import Entretien, TypeEntretien

        t = TypeEntretien.objects.first() or TypeEntretien.objects.create(nom="Vidange")
        return Entretien.objects.create(vehicule=self.v, type_entretien=t, nature="correctif", cout_pieces=0,
                                        cout_main_oeuvre=0, autres_frais=0)

    def test_photos_compressees_export_import_evacuation(self):
        import io
        import zipfile

        from core.models import Notification, Parametre
        from maintenance.models import PhotoEntretien

        e = self._entretien()
        self.assertContains(self.client.get(f"/m/entretiens/{e.pk}/"), "Ajouter les photos")
        grosse = _image()
        taille_avant = grosse.size
        r = self.client.post(f"/entretiens/{e.pk}/photos/", {"photos": [grosse, _image(800, 600, "JPEG")], "legende": "pare-choc"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(e.photos.count(), 2)
        ph = e.photos.first()
        from PIL import Image
        with Image.open(ph.image.path) as im:
            self.assertLessEqual(max(im.size), 1600)                      # réduite
            self.assertEqual(im.format, "JPEG")
        self.assertLess(ph.taille, taille_avant)
        self.assertEqual(self.client.get(ph.image.url).status_code, 200)        # visible une fois connecté
        self.assertEqual(self.client.get("/documents/../config/settings.py").status_code, 404)
        from django.test import Client
        self.assertEqual(Client().get(ph.image.url).status_code, 302)          # pas sans connexion
        # un fichier qui n'est pas une image est refusé
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.post(f"/entretiens/{e.pk}/photos/", {"photos": [SimpleUploadedFile("x.pdf", b"%PDF-1.4 rien")]})
        self.assertEqual(e.photos.count(), 2)
        # alarme quand la place se remplit (limite très basse) : cloche + tableau de bord + bandeau des notifications
        Parametre.objects.update_or_create(cle="photos_limite_mo", defaults={"valeur": 0.01})
        self.client.post(f"/entretiens/{e.pk}/photos/", {"photos": [_image(500, 500, "JPEG")]})
        self.assertTrue(Notification.objects.filter(destinataire=self.admin, lien="/photos/").exists())
        self.assertContains(self.client.get("/"), "Photos :")
        self.assertContains(self.client.get("/notifications/"), "Évacuer les photos")
        self.assertContains(self.client.get("/photos/"), "Libérer la place")
        # export ZIP
        r = self.client.post("/photos/exporter/", {"seulement": "nouvelles", "tickets": "on"})
        contenu = b"".join(r.streaming_content)
        z = zipfile.ZipFile(io.BytesIO(contenu))
        noms = z.namelist()
        self.assertIn("liste.csv", noms)
        self.assertEqual(len([n for n in noms if n.startswith("Entretiens/1234-TBA/")]), 3)
        self.assertEqual(PhotoEntretien.objects.filter(exportee_le=None).count(), 0)
        # évacuation : refusée sans la case, puis faite
        self.client.post("/photos/liberer/", {})
        self.assertEqual(PhotoEntretien.objects.count(), 3)
        self.client.post("/photos/liberer/", {"confirme": "on"})
        self.assertEqual(PhotoEntretien.objects.count(), 0)
        # import : les photos reviennent sur leur entretien, sans doublon
        from django.core.files.uploadedfile import SimpleUploadedFile as F
        self.client.post("/photos/importer/", {"zip": F("p.zip", contenu, content_type="application/zip")})
        self.assertEqual(e.photos.count(), 3)
        self.client.post("/photos/importer/", {"zip": F("p.zip", contenu, content_type="application/zip")})
        self.assertEqual(e.photos.count(), 3)
        self.client.post("/photos/importer/", {"zip": F("p.zip", b"pas un zip")})
        # suppression d'une photo : fichier effacé du disque
        import os
        ph = e.photos.first(); chemin = ph.image.path
        self.client.post(f"/photos/{ph.pk}/supprimer/")
        self.assertFalse(os.path.exists(chemin))

    def test_photo_ticket_compressee(self):
        from carburant.models import Ravitaillement

        rav = Ravitaillement(vehicule=self.v, date=timezone.now(), quantite_litres=30, prix_litre=5000, kilometrage=1000,
                             type_carburant=self.v.type_carburant)
        rav.justificatif = _image(4000, 3000)
        rav.save()
        from PIL import Image
        with Image.open(rav.justificatif.path) as im:
            self.assertLessEqual(max(im.size), 1600)

    def _equipe(self):
        from core.models import Societe
        from parc.models import Chauffeur

        s = Societe.objects.create(nom="AROVY Healthcare", sigle="AROVY")
        a = Chauffeur.objects.create(matricule="A1", nom="Andry", numero_permis="PA", societe=s)
        b = Chauffeur.objects.create(matricule="B1", nom="Bako", numero_permis="PB", societe=s)
        r = Chauffeur.objects.create(matricule="R1", nom="Rivo", numero_permis="PR", societe=s)   # sans véhicule : remplaçant
        gas = TypeCarburant.objects.get(nom="Gasoil")
        v2 = Vehicule.objects.create(code="V7", marque="Ford", modele="Ranger", categorie=self.cat, immatriculation="5548 TBF",
                                     type_carburant=gas, capacite_reservoir=70, chauffeur_principal=b)
        Vehicule.objects.filter(pk=self.v.pk).update(chauffeur_principal=a)
        self.v.refresh_from_db()
        return a, b, r, v2

    def test_planning_genere_repos_maladie_remplacant(self):
        from datetime import date, timedelta as td

        from parc.models import PlanningChauffeur

        a, b, r, v2 = self._equipe()
        lundi = date(2027, 1, 4)
        self.assertContains(self.client.get(f"/planning-chauffeurs/?debut={lundi}&jours=7"), "Générer le planning")
        self.client.post(f"/planning-chauffeurs/?debut={lundi}&jours=7", {"mode": "rotation", "nb_repos": "1"})
        self.assertEqual(PlanningChauffeur.objects.filter(date__range=(lundi, lundi + td(days=6))).count(), 21)
        for c in (a, b, r):   # 1 jour de repos chacun, jamais le même jour pour tous
            self.assertEqual(PlanningChauffeur.objects.filter(chauffeur=c, statut="repos").count(), 1)
        self.assertEqual(len(set(PlanningChauffeur.objects.filter(statut="repos").values_list("date", flat=True))), 3)
        # le jour de repos d'Andry, Rivo (libre) conduit son véhicule
        repos_a = PlanningChauffeur.objects.get(chauffeur=a, statut="repos").date
        rp = PlanningChauffeur.objects.get(chauffeur=r, date=repos_a)
        self.assertEqual((rp.vehicule, rp.remplace), (self.v, a))
        # Bako tombe malade mercredi et jeudi : remplaçant trouvé tout seul, notification
        mer = lundi + td(days=2)
        self.client.post("/planning-chauffeurs/absence/", {"chauffeur": b.pk, "type_absence": "maladie", "du": mer, "au": mer + td(days=1)})
        for j in (mer, mer + td(days=1)):
            self.assertEqual(PlanningChauffeur.objects.get(chauffeur=b, date=j).statut, "maladie")
            libre = PlanningChauffeur.objects.get(chauffeur=r, date=j)
            if libre.statut == "travail" and libre.remplace_id != a.pk:
                self.assertEqual((libre.vehicule, libre.remplace), (v2, b))
        # regénérer garde la maladie (indisponibilité enregistrée) et les cases changées à la main
        self.client.get(f"/planning-chauffeurs/case/{a.pk}/{lundi}/")
        self.client.post(f"/planning-chauffeurs/case/{a.pk}/{lundi}/", {"statut": "conge", "observations": "mariage"})
        self.client.post(f"/planning-chauffeurs/?debut={lundi}&jours=7", {"mode": "dimanche", "nb_repos": "1"})
        self.assertEqual(PlanningChauffeur.objects.get(chauffeur=a, date=lundi).statut, "conge")
        self.assertEqual(PlanningChauffeur.objects.get(chauffeur=b, date=mer).statut, "maladie")
        self.assertTrue(PlanningChauffeur.objects.filter(statut="repos", date=lundi + td(days=6)).count() >= 2)
        # export Excel
        r2 = self.client.get(f"/planning-chauffeurs/excel/?debut={lundi}&jours=7")
        self.assertEqual(r2.status_code, 200)
        self.assertIn("spreadsheet", r2["Content-Type"])
        # dates invalides refusées proprement
        r3 = self.client.post("/planning-chauffeurs/absence/", {"chauffeur": b.pk, "type_absence": "maladie", "du": mer, "au": lundi})
        self.assertContains(r3, "après la date de début")

    def test_planning_sans_remplacant_alerte(self):
        from parc.models import PlanningChauffeur

        a, b, r, v2 = self._equipe()
        auj = timezone.localdate()
        self.client.post(f"/planning-chauffeurs/?debut={auj}&jours=1", {"mode": "dimanche"})
        for c in (a, r):
            PlanningChauffeur.objects.filter(chauffeur=c, date=auj).update(statut="maladie", vehicule=None, remplace=None, genere=False)
        self.assertContains(self.client.get("/"), "sans chauffeur aujourd")
        self.assertContains(self.client.get(f"/planning-chauffeurs/?debut={auj}&jours=7"), "sans chauffeur")


TEXTE_M_TEC = "€ @ 9% m-tectracking.mg/map.php * o> 9 :\nEt M Boite de réception (... G (15) Facebook © WhatsApp & Google Traduction [ff christophe RANDRI..  ÆB YouTube © Maps JW Stream &) Tryton IMM VERIFICATION... » (© Tous les favoris\n= 79 Qk xX & Fenny £diraroy Q [A\nId! à % \\ Were : A A > 7 f; h DD 2% iis AR. fi = < ar. PRET\n- ees LE a a nr ee | eS, »\nTreceurs RER eee F} A À 2 A. N oe C2 N°3 - AROVY SA Okmm & * + PA Google Satelli... V\nN à NL RTE TR a, by De\nA as | pee y 4. à à à 0 h UR. x à 3 En\n45 M3 PT OF RU = ME RAT L \\ 64 ” Pat om %, : bas \\. Le -\na wi, Wine’ 707 m2), Æ NA. PR 520770 - AROVY Okm/n a ep Va LS\nja : ee XO . à J PNG =. » SS oA 4\nQE à := 4 4 SI Ÿ AN So, Cr C4 ae , ESS 2857TBR - DUCATO AROVY 0 km/h = Nate. 0 x © (\n. ol Dey ee by Ae BN Bt ee > >< © ON Ss\nA 11 À ge AR si. en 4 LT TT, LE On oe Z x # 4 did, ‘\næ Traceur A * À si © 4 b A hs j No A om fa” rc oy Mer Woo: At 0% \\\nf Le è. +. > be + : \\ FO ASS + ‘ :\nww WwW a aaa meant ykm/n eS ! 400 w 2 ; sd 3 raw V iA * , # . # OP Vi or ae\nné : Le Ve LT ae 8 Ny ‘ Runde CAR dh mn? LS à be oe ir ET. J\n5548TBF - MITSUBISHI : L shy N ee Ah DEN , 7 VAT) 4\nO os aii, 2.14 14-59 des 0 km/h = = | Le À : ea A > Va : % £ ( # SO IMM iff y s 1 . Yat on\n2026-12 59-10 . eh, » à ] V4 igi. 3 Me ‘ Ÿ doc A i ÿ LÉ %\n5676TBM - SPRINTER - .. - is T fi oN lod vie C2) Mets \\ J 4 ACL, ll Na § an\nO pulp 207878! ae Okm/h @ & = ry 7 | KA OURS ES NAS SN Py - à > RD Pa\neast — L eS \\. d L'Y a AS VBA LS fae +: 4 © 2x ¥ AY C2. N*3 - AROVY SA (31 km/h) À\n567 M -\\ - A e Pas . « r € Ls % v ' à Sy oh at <Q » . V ot |\n0 aly 2573T8M VO -AME omm & } e Wale Qt PQ aN > RY Bree\n80TBM - SPRINTER - ... \" in 4 2 * AV; GON ge AE a d # Yarn\\, hi re es\nOC wap STEM on + À | AR a AZ ar) | (NETS\nee ae, aut, By Ss AON} OS M A + 4 à ms P< |\n568 M - ARO\\ = CIN À. . #7 /< ees. PE A? Le \\ ‘ x be Sy a as ee Je\nO kb lee A Papal 0 km/h ES s A. vt. Le 7 ~ 4 NY. BE & aus wr N\\ f Xe Ag “ow Ne oe A\na ig =: E: | 4 UE 4 ; CAN 19 4 y a? Z Lo. À ai a Leaflet\n54> A M EN cy N ’ Ae, ea Fs >) ae 5 a\nal pes Okmn # Palesn vi BA UN AAA OPS AS Imagerie ©2025 Airbus, Maxar Technologies | Conditions d'utilisation\nO we bras RAIN 0 km/h : Donnée Graphe Messages x\nFi : A 6431 TBE - AROVY okmh . i= Capacité réser... 37.5L HN VIN FG © Temps (positio 2026-12-14 14:59:11 X Asy\nm0 EN : RE | AR = B Carte SIM 032 03 995 82 |} Addresse Hôpital Joseph Ravoahangy-An... © Time (server) 2026-12-14 14:59:14\na ws 0 km/h A .\nét À Etat Ralenti du moteur 15 Min 13S & Altitude Om fh Vitesse 0 km/h\n6456TBN - KWID - ARO...\nOC mle re Srey 0 km/h H FA immatriculation 6456TBN & Angle 0° © Zone la plus pr.. IMM (0.00 km)\n0° À 8307TBC - AROVY Sie » & Modèle RENAULT KWID @ Marqueur le pl HOME 2 (6.92 km) @r CONTACT MOTEUR ALLUME\n= ee . 901 Odomètre 87148 km Q Position 18.918880 °, 47.518240° & Niveau carbur 14.93 Litres\nO ee 2-14 1459-05 7 km/h 1h 5\nBrees ieee wv eee »\n- R7ECTARA. TOVNTEZ BI\nE EO\n"
