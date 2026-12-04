#!/bin/bash
# Mise à jour sur PythonAnywhere (console Bash) :  bash ~/fleet-manager-pro/deployer.sh
set -e
cd ~/fleet-manager-pro
git pull --ff-only
source ~/.virtualenvs/fleet/bin/activate
pip install -q -r requirements.txt
mkdir -p donnees
python manage.py migrate --noinput
python manage.py init_fleet
python manage.py init_societes
python manage.py collectstatic --noinput -v0
python manage.py check --deploy --fail-level ERROR
touch /var/www/$(whoami)_pythonanywhere_com_wsgi.py
echo "Mise à jour terminée."
