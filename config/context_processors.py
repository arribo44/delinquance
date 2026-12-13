from django.conf import settings


def theme_actif(request):
    """Thème du cookie s'il fait partie de la liste fermée, sinon le thème par défaut"""
    valeur = request.COOKIES.get(settings.THEME_COOKIE, "")
    codes = {code for code, _ in settings.THEMES}
    if valeur in codes:
        return valeur
    return settings.THEME_PAR_DEFAUT if settings.THEME_PAR_DEFAUT in codes else settings.THEMES[0][0]


def application(request):
    return {
        "theme": theme_actif(request),
        "version": settings.VERSION,
        "themes": settings.THEMES,
        "explorateur_actif": settings.EXPLORATEUR_ACTIF,
        "verifier_datagouv": settings.DATAGOUV_VERIFIER,
        "debug": settings.DEBUG,
    }
