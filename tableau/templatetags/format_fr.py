"""Formatage des nombres à la française (espace fine insécable, virgule décimale)"""

import math

from django import template

register = template.Library()
ESPACE = " "


def _absent(v):
    return v is None or v == "" or (isinstance(v, float) and math.isnan(v))


@register.filter
def nombre(v, decimales=0):
    """12345.6 -> « 12 346 » ; avec décimales : « 12 345,60 »"""
    if _absent(v):
        return "–"
    try:
        texte = f"{float(v):,.{int(decimales)}f}"
    except (TypeError, ValueError):
        return v
    return texte.replace(",", ESPACE).replace(".", ",")


@register.filter
def taux(v):
    return nombre(v, 2)


@register.filter
def variation(v):
    """0.0532 -> « +5,3 % »"""
    if _absent(v):
        return "–"
    return f"{float(v) * 100:+.1f}".replace(".", ",") + f"{ESPACE}%"


@register.filter
def ecart(v):
    """Écart signé à 2 décimales : « +1,25 »"""
    if _absent(v):
        return "–"
    return f"{float(v):+.2f}".replace(".", ",")


@register.filter
def sens(v):
    """Classe CSS d'une hausse (défavorable) ou d'une baisse de la délinquance"""
    if _absent(v) or float(v) == 0:
        return "neutre"
    return "hausse" if float(v) > 0 else "baisse"


@register.filter
def taille(octets):
    """16095547 -> « 16,1 Mo » (unités décimales, comme data.gouv.fr)"""
    if _absent(octets):
        return "taille inconnue"
    octets = float(octets)
    for unite, facteur in (("Go", 1e9), ("Mo", 1e6), ("ko", 1e3)):
        if octets >= facteur:
            valeur = octets / facteur
            return nombre(valeur, 0 if valeur >= 100 else 1) + f"{ESPACE}{unite}"
    return f"{int(octets)}{ESPACE}o"


MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]


@register.filter
def date_fr(v):
    """« 2026-07-09 » ou « 2026-07-09T12:00:00+00:00 » -> « 9 juillet 2026 »"""
    try:
        annee, mois, jour = (int(x) for x in str(v)[:10].split("-"))
        return f"{jour}{'er' if jour == 1 else ''} {MOIS[mois - 1]} {annee}"
    except (ValueError, IndexError):
        return v or "–"


@register.filter
def contient(conteneur, element):
    return element in conteneur
