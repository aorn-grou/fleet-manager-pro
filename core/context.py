def installation(request):
    if request.path.startswith("/admin/login"):
        from .views import administrateur_existe
        return {"premiere_installation": not administrateur_existe()}
    return {}
