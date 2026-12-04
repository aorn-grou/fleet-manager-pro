from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import QuestionSecrete

AUTRE = "__autre__"


class QuestionSecreteMixin(forms.Form):
    """Champs communs : choix d'une question (ou question personnelle) + réponse."""

    question = forms.ChoiceField(label="Question secrète")
    question_perso = forms.CharField(label="Votre propre question", max_length=200, required=False)
    reponse = forms.CharField(
        label="Réponse secrète", max_length=120, widget=forms.PasswordInput(render_value=True),
        help_text="Servira si vous oubliez votre mot de passe. Majuscules et accents ne comptent pas.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["question"].choices = [(q, q) for q in QuestionSecrete.QUESTIONS] + [(AUTRE, "Écrire ma propre question…")]

    def clean(self):
        donnees = super().clean()
        if donnees.get("question") == AUTRE:
            if not (donnees.get("question_perso") or "").strip():
                self.add_error("question_perso", "Écrivez votre question.")
            donnees["question_finale"] = (donnees.get("question_perso") or "").strip()
        else:
            donnees["question_finale"] = donnees.get("question")
        if len((donnees.get("reponse") or "").strip()) < 3:
            self.add_error("reponse", "La réponse doit contenir au moins 3 caractères.")
        return donnees

    def enregistrer_question(self, user):
        qs, _ = QuestionSecrete.objects.get_or_create(utilisateur=user, defaults={"question": ""})
        qs.question = self.cleaned_data["question_finale"]
        qs.definir_reponse(self.cleaned_data["reponse"])
        qs.save()
        return qs


class PremierAdministrateurForm(QuestionSecreteMixin, UserCreationForm):
    first_name = forms.CharField(label="Prénom", max_length=150, required=False)
    last_name = forms.CharField(label="Nom", max_length=150, required=False)
    email = forms.EmailField(label="E-mail", required=False)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")
        help_texts = {"username": "Un seul mot, sans espace. Exemple : toky"}

    field_order = ["username", "first_name", "last_name", "email", "password1", "password2", "question", "question_perso", "reponse"]


class QuestionSecreteForm(QuestionSecreteMixin):
    mot_de_passe = forms.CharField(label="Votre mot de passe actuel", widget=forms.PasswordInput)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_mot_de_passe(self):
        mdp = self.cleaned_data["mot_de_passe"]
        if not self.user.check_password(mdp):
            raise forms.ValidationError("Mot de passe incorrect.")
        return mdp


class IdentifiantForm(forms.Form):
    username = forms.CharField(label="Nom d'utilisateur", max_length=150)


class NouveauMotDePasseForm(forms.Form):
    reponse = forms.CharField(label="Réponse secrète", max_length=120, widget=forms.PasswordInput)
    password1 = forms.CharField(label="Nouveau mot de passe", widget=forms.PasswordInput,
                                help_text="Au moins 10 caractères, pas uniquement des chiffres.")
    password2 = forms.CharField(label="Confirmez le nouveau mot de passe", widget=forms.PasswordInput)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        d = super().clean()
        if d.get("password1") and d.get("password1") != d.get("password2"):
            self.add_error("password2", "Les deux mots de passe ne correspondent pas.")
        elif d.get("password1"):
            try:
                password_validation.validate_password(d["password1"], self.user)
            except forms.ValidationError as e:
                self.add_error("password1", e)
        return d
