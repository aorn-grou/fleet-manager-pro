# Installation sur PythonAnywhere (une seule fois)

Dans une **console Bash** du compte :

```sh
git clone https://github.com/aorn-grou/fleet-manager-pro.git
mkvirtualenv fleet --python=python3.10
cd fleet-manager-pro && pip install -r requirements.txt
cp .env.exemple .env
python -c "import secrets; print('FLEET_SECRET_KEY=' + secrets.token_urlsafe(50))" >> .env
nano .env        # supprimer l'ancienne ligne FLEET_SECRET_KEY et mettre le bon nom de domaine
mkdir -p donnees
python manage.py migrate
python manage.py init_fleet
python manage.py collectstatic --noinput
python manage.py createsuperuser
```

Onglet **Web** → Add a new web app → Manual configuration → Python 3.10, puis :
- Source code : `/home/<compte>/fleet-manager-pro`
- Virtualenv : `/home/<compte>/.virtualenvs/fleet`
- Static files : `/static/` → `/home/<compte>/fleet-manager-pro/staticfiles`
- Fichier WSGI : remplacer le contenu par

```python
import os, sys
chemin = "/home/<compte>/fleet-manager-pro"
if chemin not in sys.path:
    sys.path.insert(0, chemin)
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
```
- Force HTTPS : Enabled, puis **Reload**.
