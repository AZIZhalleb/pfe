"""Catégorisation fallback FR + tunisien (darija/arabizi) avec signaux exploitables par la fusion IA."""

import re


def _normalize_tunisian(text: str) -> str:
    """Normalise les variantes tunisiennes/arabizi fréquentes pour améliorer le matching."""
    t = text.lower()
    t = t.replace("'", " ")
    # Arabizi common digits -> latin approximations
    t = t.replace("3", "a")
    t = t.replace("5", "kh")
    t = t.replace("7", "h")
    t = t.replace("8", "gh")
    t = t.replace("9", "q")
    # Common variants
    t = t.replace("mouch", "mesh")
    t = t.replace("moch", "mesh")
    t = t.replace("manich", "ma nich")
    t = t.replace("mouchkila", "moushkla")
    t = t.replace("merciii", "merci")
    t = t.replace("merciiiii", "merci")
    # Collapse extra spaces
    return re.sub(r"\s+", " ", t).strip()


def _word_re(word: str) -> re.Pattern[str]:
    """Mot entier (évite que « content » matche dans « mécontent »)."""
    return re.compile(rf"(?<![\w]){re.escape(word)}(?![\w])", re.IGNORECASE)


def _any_keyword(t: str, words: tuple[str, ...]) -> bool:
    for w in words:
        if _word_re(w).search(t):
            return True
    return False


POSITIVE_PHRASES: tuple[str, ...] = (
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
    "behy",
    "behi",
    "mriguel",
    "yaatik saha",
    "yaatikom saha",
    "nhebbkom",
    "nhebkom",
    # "nheb" / "n7eb" : matching mot entier uniquement (évite faux positif dans d'autres mots)
    "3jebni",
    "ajebni",
    "3ayechkom",
    "aayechkom",
    "barakallah fik",
    "baraka allah fik",
    "allah ybarek",
    "labes",
    "mlih",
    "mliha",
    "barcha behi",
    "يعطيك الصحة",
    "يعطيكم الصحة",
    "شكرا",
    "شكرا برشا",
    "باهي",
    "مليح",
    "عجبني",
    "بالحق روعة",
    "روعة",
    "رائع",
    "ممتاز",
    "taraji ya dawla",
    "taraji",
    "ya dawla",
    "ترجي يا دولة",
)

STRONG_NEGATIVE: tuple[str, ...] = (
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
    "mesh behi",
    "mouch behi",
    "khayeb",
    "aayit barcha",
    "msakkar",
    "taabt",
    "taebt",
    "ghalta kbira",
    "machi maaqoul",
    "ma weselch",
    "mawselch",
    "ma wsalch",
    "matjawebch",
    "ma tjewbouch",
    "ma jawebtounich",
    "matousselnich",
    "sans réponse",
    "pas arrivée",
    "pas arrivee",
    "ما جاوبتونيش",
    "ما جاوبوش",
    "ما رديتوش",
    "تجاهل",
    "ma yekhdemch",
    "meyekhdemch",
    "ma yefta7ch",
    "refused",
    "رفض",
    "ماعادش",
    "موش باهي",
    "wala basif",
    "wala haka",
    "w basif",
    "mesh normal",
    "mouch normal",
)

# Coupure réseau / connexion (réclamation technique) — FR + tunisien + arabe.
NETWORK_SERVICE_WORDS: tuple[str, ...] = (
    "reseau",
    "réseau",
    "rezzo",
    "rizzo",
    "rizoo",
    "ريزو",
    "الريزو",
    "rézo",
    "rezo",
    "connexion",
    "connection",
    "كونيكسيون",
    "كونكسيون",
    "كوناكسيون",
    "internet",
    "wifi",
    "wi-fi",
    "4g",
    "5g",
    "3g",
    "debit",
    "débit",
    "forfait",
)

NETWORK_DOWN_WORDS: tuple[str, ...] = (
    "طايح",
    "مقصوص",
    "مقصوصة",
    "مقطوع",
    "مقطوعة",
    "coupé",
    "coupe",
    "coupée",
    "coupee",
    "coupure",
    "down",
    "hors service",
    "ne marche pas",
    "ma yekhdemch",
    "meyekhdemch",
    "ما يخدمش",
    "ماخدمش",
    "ساقط",
    "منقطع",
    "منقطعة",
    "faible",
    "lent",
    "lente",
    "lenteur",
    "instable",
    "aucune connexion",
    "pas de connexion",
    "pas de connection",
    "no connection",
    "sans internet",
    "sans connexion",
    "plus internet",
    "plus de reseau",
    "plus de réseau",
    "pas a la hauteur",
    "pas à la hauteur",
)

# Politesse seule (« شكرا », « merci ») ne doit pas transformer une panne en positif.
POLITE_CLOSINGS: tuple[str, ...] = (
    "merci",
    "شكرا",
    "شكرا برشا",
    "svp",
    "s il vous plait",
    "s'il vous plaît",
    "بربي",
    "حل وشكرا",
    "و شكرا",
    "وشكرا",
)


def looks_like_network_outage(text: str) -> bool:
    """True si le message décrit une panne/coupure réseau ou connexion."""
    t = _normalize_tunisian(text)
    has_network = any(w in t for w in NETWORK_SERVICE_WORDS)
    has_down = any(w in t for w in NETWORK_DOWN_WORDS)
    return has_network and has_down


# Intention d'achat / de commande (aucune réclamation) — français, tunisien, arabizi, arabe.
COMMERCIAL_INTENT: tuple[str, ...] = (
    "je veux commander",
    "je souhaite commander",
    "je voudrais commander",
    "je veux acheter",
    "je voudrais acheter",
    "passer une commande",
    "passer commande",
    "faire une commande",
    "je veux souscrire",
    "je souhaite souscrire",
    "je veux m abonner",
    "nheb nchri",
    "nheb nachri",
    "nheb naadi commande",
    "naadi commande",
    "nheb ncommandi",
    "نحب نشري",
    "نحب نشتري",
    "باش نشري",
    "نشري",
    "نشتري",
    "شراء",
    "نحب نعدى كموند",
    "نعدى كموند",
    "نحب نعدي كموند",
    "نعدي كموند",
    "نحب نعمل كموند",
    "نحب كموند",
    "نحب نبدا كموند",
)


def sentiment_signal_counts(text: str) -> tuple[int, int]:
    """Compte les signaux (positifs, négatifs) sur texte normalisé."""
    t = _normalize_tunisian(text)
    pos = sum(1 for p in POSITIVE_PHRASES if p in t)
    neg = sum(1 for n in STRONG_NEGATIVE if n in t)

    # "content"/"contente" en mot entier (pas dans mécontent)
    if _word_re("content").search(t) or _word_re("contente").search(t):
        pos += 1
    # Arabizi positif : nheb / n7eb en mot entier seulement
    if _word_re("nheb").search(t) or _word_re("n7eb").search(t):
        pos += 1

    # Panne réseau : signaux négatifs techniques + ignorer la politesse de fin.
    if looks_like_network_outage(text):
        neg += 2
        for closing in POLITE_CLOSINGS:
            if closing in t:
                pos = max(0, pos - 1)
    return pos, neg


def categorize_keywords(text: str) -> tuple[str, str, str]:
    t = _normalize_tunisian(text)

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
            "khalast",
            "khales",
            "flous",
            "floos",
            "masari",
            "versement",
            "carte",
            "virement",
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
            "ma weselch",
            "mawselch",
            "ma wsalch",
            "mzal ma wesel",
            "taakhir",
            "takhir",
            "retardet",
            "wsel",
            "wasel",
            "livri",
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
            "ma yekhdemch",
            "meyekhdemch",
            "mat7alch",
            "ma yefta7ch",
            "crash",
            "blok",
            "bloque",
            "5g",
            "4g",
            "3g",
            "khg",
            "wifi",
            "wi-fi",
            "connexion",
            "connection",
            "كونيكسيون",
            "كونكسيون",
            "debit",
            "débit",
            "forfait",
            "coupure",
            "internet",
            "reseau",
            "réseau",
            "rezzo",
            "ريزو",
            "الريزو",
            "طايح",
            "مقصوص",
            "مقصوصة",
            "مقطوع",
            "مقطوعة",
            "rupture",
            "lenteur",
        )
    ) or _word_re("lent").search(t) or looks_like_network_outage(text):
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
            "matjawebch",
            "ma tjewbouch",
            "ma jawebtounich",
            "matousselnich",
            "ma najamtech nousel",
            "pas de reponse",
            "sans reponse",
            "ما جاوبتونيش",
            "ما جاوبوش",
            "ما رديتوش",
            "بربي جاوبوني",
        )
    ):
        category = "relation_client"
    else:
        category = "autre"

    # --- Intention commerciale (achat / commande) sans réclamation ---
    # Ex. « بربي نحب نعدى كموند » = « je veux passer une commande » : ce n'est pas
    # une plainte et ne doit pas déclencher appel prioritaire / e-mail d'excuse.
    if category == "autre":
        _, _neg = sentiment_signal_counts(text)
        if _neg == 0 and any(kw in t for kw in COMMERCIAL_INTENT):
            category = "commercial"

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
        "bara",
        "tawa",
        "fisaa",
        "brabi",
        "bech nechki",
        "nchki",
        "nheb hal taw",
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
        "mazel",
        "mzel",
        "baad",
        "stanit",
        "mestani",
        "mouch normal",
        "mesh normal",
        "sans réponse",
        "sans reponse",
        "ma jawebtounich",
        "ما جاوبتونيش",
        "ما جاوبوش",
        "ما رديتوش",
        "بربي جاوبوني",
    )

    if any(w in t for w in high_urgency):
        urgency = "haute"
    elif any(w in t for w in medium_urgency):
        urgency = "moyenne"
    else:
        urgency = "basse"

    # --- Sentiment : mots entiers pour le négatif (évite faux positifs) ---
    pos_count, neg_count = sentiment_signal_counts(text)
    if neg_count > pos_count and neg_count > 0:
        sentiment = "négatif"
    elif pos_count > neg_count and pos_count > 0:
        sentiment = "positif"
    else:
        sentiment = "neutre"

    if sentiment == "négatif" and urgency == "basse":
        if _any_keyword(
            t,
            ("furieux", "énervé", "enervé", "en colère", "inadmissible", "arnaque", "mécontent", "mecontent"),
        ):
            urgency = "moyenne"

    # Une intention d'achat claire reste neutre et non urgente.
    if category == "commercial":
        return "commercial", "basse", "neutre"

    # Coupure réseau/connexion : forcer réclamation technique actionnable.
    # Ex. « الريزو طايح .. كونيكسيون مقصوصة .. حل وشكرا »
    if looks_like_network_outage(text):
        category = "produit_technique"
        sentiment = "négatif"
        if urgency == "basse":
            urgency = "moyenne"

    return category, urgency, sentiment
