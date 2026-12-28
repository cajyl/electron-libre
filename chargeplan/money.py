"""Écrire un prix : TTC, ou hors taxe pour une société qui récupère la TVA (demande d'Augustin du 23/12/2026).

Tout est compté et gardé TTC (bornes, tarifs, prix payés, seuils) : seule l'écriture change, ici pour les phrases du serveur
(messages, raisons, bilan), dans `eur()` de l'appli web et dans `Fmt.eur` de l'iPhone. Un prix hors taxe le dit toujours
(« 0,29 € HT ») ; un prix sans mention est TTC. Le stationnement n'est jamais converti : ce n'est pas une recharge."""

from __future__ import annotations

VAT_RATE = 20.0   # la recharge en France métropolitaine ; réglable (`prices.vat_rate`)

_ht = False
_rate = VAT_RATE


def configure(ht: bool | None = None, rate: float | None = None) -> None:
    global _ht, _rate
    if ht is not None:
        _ht = bool(ht)
    if rate is not None:
        _rate = max(0.0, float(rate))


def is_ht() -> bool:
    return _ht


def rate() -> float:
    return _rate


def shown(ttc: float) -> float:
    return ttc / (1 + _rate / 100) if _ht else ttc


def unit() -> str:
    return "€ HT" if _ht else "€"


def eur(ttc: float | None, digits: int = 2) -> str:
    """« 0,35 € » ou « 0,29 € HT »."""
    return "?" if ttc is None else f"{round(shown(ttc), digits) + 0.0:.{digits}f}".replace(".", ",") + " " + unit()


def fine(ttc: float) -> str:
    """Un prix à la minute ou au kWh : la troisième décimale seulement si elle compte (« 0,50 € », « 0,075 € »)."""
    return eur(ttc, 2 if abs(shown(ttc) * 100 - round(shown(ttc) * 100)) < 0.05 else 3)


def view() -> dict:
    """Pour les applis : les montants des API restent TTC, c'est l'affichage qui convertit."""
    return {"ht": _ht, "vat_rate": _rate}


def quoted(note: str) -> str:
    """Une note qui cite une grille de prix telle quelle (« 0,49 €/kWh le plus souvent ») : TTC, et on le dit en mode hors taxe."""
    return f"{note} (prix TTC)" if _ht and "€" in note and "€ HT" not in note else note
