from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"
    verbose_name = "Paramètres et administration"

    def ready(self):
        from . import signals  # noqa: F401
