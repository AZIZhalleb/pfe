"""Catégorisation par mots-clés (repli si pas d’IA). Listes élargies pour le français (réclamations)."""

import re


def _word_re(word: str) -> re.Pattern[str]:
    """Mot entier (évite que « content » matche dans « mécontent »)."""
    return re.compile(rf"(?<![\w]){re.escape(word)}(?![\w])", re.IGNORECASE)


def _any_keyword(t: str, words: tuple[str, ...]) -> bool:
    for w in words:
        if _word_re(w).search(t):
            return True
    return False


def categorize_keywords(text: str) -> tuple[str, str, str]:
    t = text.lower()

    # --- Catégorie ---
    if any(
        w in t
        for w in (
            "remboursement",
            "refund",
            "facture",
            "prélèvement",
            "carte bancaire",
            "paiement",
            "argent",
            "rembourser",
        )
    ):
        category = "paiement"
    elif any(
        w in t
        for w in (
            "livraison",
            "colis",
            "retard",
            "transport",
            "suivi",
            "livreur",
            "commande pas arrivée",
            "pas reçu",
            "expédition",
            "point relais",
        )
    ):
        category = "logistique"
    elif any(
        w in t
        for w in (
            "cassé",
            "défectueux",
            "panne",
            "ne marche pas",
            "bug",
            "application",
            "produit défectueux",
            "débloquer",
        )
    ):
        category = "produit_technique"
    elif any(
        w in t
        for w in (
            "service client",
            "conseiller",
            "réponse",
            "joindre",
            "appeler",
            "hotline",
            "sav",
        )
    ):
        category = "relation_client"
    else:
        category = "autre"

    # --- Urgence ---
    high_urgency = (
        "urgent",
        "urgence",
        "immédiat",
        "immédiatement",
        "scandale",
        "tribunal",
        "avocat",
        "plainte formelle",
        "j'exige",
        "j exige",
        "inacceptable",
        "intolérable",
        "catastrophique",
        "gravissime",
        "stop",
        "honte",
        "désastre",
        "mensonge",
        "escroquerie",
        "arnaque",
    )
    medium_urgency = (
        "dès que possible",
        "rapidement",
        "vite",
        "au plus vite",
        "bientôt",
        "relance",
        "toujours pas",
        "encore rien",
        "plusieurs jours",
        "une semaine",
        "attends depuis",
        "délai",
        "retard",
        "en retard",
        "trop tard",
    )

    if any(w in t for w in high_urgency):
        urgency = "haute"
    elif any(w in t for w in medium_urgency):
        urgency = "moyenne"
    else:
        urgency = "basse"

    # --- Sentiment : mots entiers pour le négatif (évite faux positifs) ---
    strong_negative = (
        "furieux",
        "furieuse",
        "énervé",
        "énervée",
        "enervé",
        "enervée",
        "en colère",
        "mécontent",
        "mécontente",
        "mecontent",
        "mecontente",
        "colère",
        "déçu",
        "déçue",
        "insatisfait",
        "insatisfaite",
        "horrible",
        "nul",
        "nulle",
        "inadmissible",
        "révolté",
        "révoltée",
        "dégoûté",
        "dégoûtée",
        "frustré",
        "frustrée",
        "honteux",
        "aberrant",
        "scandaleux",
        "vol",
        "volé",
        "arnaque",
        "escroquerie",
        "arnaqueur",
    )

    # Phrases positives (sous-chaînes sûres)
    positive_phrases = (
        "merci",
        "super",
        "parfait",
        "ravie",
        "ravi",
        "excellent",
        "bravo",
        "satisfait",
        "satisfaite",
        "heureux",
        "heureuse",
        "recommand",
        "suis content",
        "suis contente",
        "très content",
        "tres content",
        "plutôt content",
    )

    if _any_keyword(t, strong_negative):
        sentiment = "négatif"
    elif any(p in t for p in positive_phrases) or _word_re("content").search(t) or _word_re("contente").search(t):
        # « content » seul comme mot entier (pas dans mécontent — déjà traité au-dessus)
        sentiment = "positif"
    else:
        sentiment = "neutre"

    if sentiment == "négatif" and urgency == "basse":
        if _any_keyword(
            t,
            ("furieux", "énervé", "enervé", "en colère", "inadmissible", "arnaque", "mécontent", "mecontent"),
        ):
            urgency = "moyenne"

    return category, urgency, sentiment
