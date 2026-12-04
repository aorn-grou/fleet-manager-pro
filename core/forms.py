from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User


class PremierAdministrateurForm(UserCreationForm):
    first_name = forms.CharField(label="Prénom", max_length=150, required=False)
    last_name = forms.CharField(label="Nom", max_length=150, required=False)
    email = forms.EmailField(label="E-mail", required=False)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")
        help_texts = {"username": "Un seul mot, sans espace (lettres, chiffres, . @ + - _). Exemple : toky"}
