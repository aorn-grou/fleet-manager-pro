"""Montant en toutes lettres (français), pour les factures."""
U = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze", "treize",
     "quatorze", "quinze", "seize", "dix-sept", "dix-huit", "dix-neuf"]
D = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}


def _cent(n):
    if n < 20:
        return U[n]
    if n < 70:
        d, u = divmod(n, 10)
        return D[d] + ("" if u == 0 else (" et un" if u == 1 else "-" + U[u]))
    if n < 80:
        return "soixante" + (" et onze" if n == 71 else "-" + U[n - 60])
    if n < 100:
        r = n - 80
        return "quatre-vingts" if r == 0 else "quatre-vingt-" + U[r]
    c, r = divmod(n, 100)
    tete = "cent" if c == 1 else U[c] + " cent" + ("s" if r == 0 else "")
    return tete if r == 0 else tete + " " + _cent(r)


def en_lettres(n):
    n = int(round(n))
    if n == 0:
        return "zéro"
    morceaux = []
    for valeur, nom in ((10**9, "milliard"), (10**6, "million"), (1000, "mille")):
        q, n = divmod(n, valeur)
        if q:
            if nom == "mille":
                morceaux.append("mille" if q == 1 else _cent(q).replace("cents", "cent").replace("vingts", "vingt") + " mille")
            else:
                morceaux.append(f"{_cent(q)} {nom}{'s' if q > 1 else ''}")
    if n:
        morceaux.append(_cent(n))
    return " ".join(morceaux)
