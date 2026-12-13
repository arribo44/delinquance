import unicodedata


def normaliser(texte):
    """Minuscules sans accents ni tirets/apostrophes, pour une recherche tolérante"""
    texte = unicodedata.normalize("NFD", str(texte).lower())
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    for separateur in "-'’":
        texte = texte.replace(separateur, " ")
    return " ".join(texte.split())
