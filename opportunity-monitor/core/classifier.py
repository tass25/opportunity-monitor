"""
Opportunity classifier — language groups and sector tagging.

Two classification axes:
1. Language group: Francophone / Anglophone / Other (based on country)
2. Sector tags: mapped to Deloitte service lines (keyword-based, static)

Designed for Deloitte internal use — sectors reflect Deloitte's actual
practice areas, and irrelevant sectors (construction, agriculture, etc.)
are tagged so they can be filtered out.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 1. COUNTRY → LANGUAGE GROUP
# ---------------------------------------------------------------------------

# Normalised to lowercase. Includes FR + EN name variants.
_FRANCOPHONE: set[str] = {
    # --- Africa ---
    "algeria", "algérie",
    "benin", "bénin",
    "burkina faso",
    "burundi",
    "cameroon", "cameroun",
    "central african republic", "centrafrique", "république centrafricaine",
    "chad", "tchad",
    "comoros", "comores",
    "congo",
    "democratic republic of congo", "drc", "rdc", "rd congo",
    "république démocratique du congo",
    "cote d'ivoire", "côte d'ivoire", "ivory coast",
    "djibouti",
    "equatorial guinea", "guinée équatoriale",
    "gabon",
    "guinea", "guinée",
    "madagascar",
    "mali",
    "mauritania", "mauritanie",
    "mauritius", "maurice",
    "morocco", "maroc",
    "niger",
    "rwanda",
    "senegal", "sénégal",
    "seychelles",
    "togo",
    "tunisia", "tunisie",
    # --- Europe ---
    "france",
    "belgium", "belgique",
    "luxembourg",
    "monaco",
    "switzerland", "suisse",
    # --- Americas ---
    "canada",
    "haiti", "haïti",
    # --- Middle East ---
    "lebanon", "liban",
    # --- Pacific ---
    "vanuatu",
    # --- Regions (from AfDB/World Bank data) ---
    "western and central africa",
    "afrique de l'ouest",
    "afrique centrale",
}

_ANGLOPHONE: set[str] = {
    # --- Africa ---
    "botswana",
    "ethiopia", "éthiopie",
    "gambia", "gambie",
    "ghana",
    "kenya",
    "lesotho",
    "liberia", "libéria",
    "malawi",
    "mozambique",
    "namibia", "namibie",
    "nigeria", "nigéria",
    "sierra leone",
    "somalia", "somalie",
    "south africa", "afrique du sud",
    "south sudan", "soudan du sud",
    "sudan", "soudan",
    "eswatini", "swaziland",
    "tanzania", "tanzanie",
    "uganda", "ouganda",
    "zambia", "zambie",
    "zimbabwe",
    "angola",
    "eritrea", "érythrée",
    # --- Other ---
    "united states", "usa", "états-unis",
    "united kingdom", "uk", "royaume-uni",
    "australia", "australie",
    "new zealand", "nouvelle-zélande",
    "india", "inde",
    "pakistan",
    "philippines",
    "indonesia", "indonésie",
    "jamaica", "jamaïque",
    "trinidad and tobago",
    "barbados", "barbade",
    # --- Regions ---
    "eastern and southern africa",
    "east africa",
    "southern africa",
    "sub-saharan africa",
}


def classify_language_group(country: str | None) -> str:
    """Classify a country into FR / EN / Other."""
    if not country:
        return "Other"
    lower = country.strip().lower()
    if lower in _FRANCOPHONE:
        return "FR"
    if lower in _ANGLOPHONE:
        return "EN"
    # Partial match for regions / multi-country entries
    for name in _FRANCOPHONE:
        if name in lower or lower in name:
            return "FR"
    for name in _ANGLOPHONE:
        if name in lower or lower in name:
            return "EN"
    return "Other"


# ---------------------------------------------------------------------------
# 2. SECTOR TAGS — mapped to Deloitte service lines
# ---------------------------------------------------------------------------

# Each entry: (tag_label, [keywords_fr_en])
# Order matters: first match wins for primary tag, but we assign ALL matches.
_SECTOR_RULES: list[tuple[str, list[str]]] = [
    ("IT & Technology", [
        "information technology", "informatique", "digital", "software",
        "logiciel", "cybersecurity", "cybersécurité", "cloud", "data",
        "erp", "sap", "ict", "tic", "système d'information",
        "information system", "network", "réseau", "application",
        "platform", "plateforme", "database", "base de données",
        "web", "e-government", "e-gouvernement", "it ", " it,",
        "digital skills", "compétences numériques", "automation",
        "artificial intelligence", "intelligence artificielle",
        "machine learning", "blockchain",
    ]),
    ("Audit & Assurance", [
        "audit", "assurance", "commissariat", "certification",
        "financial statement", "états financiers", "internal audit",
        "audit interne", "external audit", "audit externe",
        "vérification", "statutory audit", "contrôle des comptes",
        "financial audit", "audit financier",
    ]),
    ("Consulting", [
        "consulting", "conseil", "advisory", "strategy", "stratégie",
        "management consulting", "transformation", "reform", "réforme",
        "organizational", "organisationnel", "institutional",
        "institutionnel", "capacity building", "renforcement",
        "technical assistance", "assistance technique",
        "feasibility study", "étude de faisabilité",
        "diagnostic", "assessment", "évaluation",
        "monitoring and evaluation", "suivi-évaluation", "suivi et évaluation",
        "project management", "gestion de projet",
    ]),
    ("Tax & Legal", [
        "tax", "fiscal", "impôt", "legal", "juridique",
        "compliance", "conformité", "regulatory", "réglementaire",
        "customs", "douane", "transfer pricing", "prix de transfert",
        "vat", "tva",
    ]),
    ("Risk Advisory", [
        "risk", "risque", "governance", "gouvernance",
        "internal control", "contrôle interne", "anti-fraud",
        "anti-corruption", "due diligence", "aml",
        "anti-money laundering", "blanchiment",
        "environmental and social", "environnemental et social",
        "safeguard", "sauvegarde",
    ]),
    ("Financial Advisory", [
        "m&a", "merger", "fusion", "acquisition",
        "restructuring", "restructuration", "valuation", "évaluation",
        "transaction", "financial advisory", "conseil financier",
        "investment", "investissement", "privatization", "privatisation",
        "ppp", "public private partnership", "partenariat public",
    ]),
    ("Human Capital", [
        "human resources", "ressources humaines", "hr ",
        "training", "formation", "recruitment", "recrutement",
        "staffing", "capacity development", "développement des capacités",
        "change management", "gestion du changement",
        "organizational development", "développement organisationnel",
    ]),
    # --- Not Deloitte core business (tagged for filtering) ---
    ("Construction", [
        "construction", "btp", "travaux publics", "génie civil",
        "bâtiment", "building construction", "road", "route",
        "bridge", "pont", "highway", "autoroute", "dam", "barrage",
        "irrigation", "water supply", "adduction d'eau",
        "rehabilitation of", "réhabilitation de",
        "civil works", "travaux de génie",
    ]),
    ("Agriculture", [
        "agriculture", "farming", "élevage", "livestock",
        "seeds", "semences", "fertilizer", "engrais",
        "crop", "culture", "fisheries", "pêche",
        "agro-processing", "agro",
    ]),
    ("Medical & Health Supplies", [
        "medical equipment", "équipement médical", "pharmaceutical",
        "médicaments", "vaccine", "vaccin", "hospital equipment",
        "laboratory", "laboratoire", "health supplies",
        "fournitures médicales",
    ]),
    ("Transport & Vehicles", [
        "vehicles", "véhicules", "fleet", "flotte",
        "transport equipment", "matériel de transport",
        "delivery of vehicles", "livraison de véhicules",
    ]),
    ("Supplies & Equipment", [
        "supply and delivery", "fourniture et livraison",
        "office supplies", "fournitures de bureau",
        "furniture", "mobilier", "equipment supply",
        "printing", "imprimerie",
    ]),
]

# Sectors that are NOT Deloitte core business
NON_DELOITTE_SECTORS: set[str] = {
    "Construction",
    "Agriculture",
    "Medical & Health Supplies",
    "Transport & Vehicles",
    "Supplies & Equipment",
}

DELOITTE_SECTORS: set[str] = {
    "IT & Technology",
    "Audit & Assurance",
    "Consulting",
    "Tax & Legal",
    "Risk Advisory",
    "Financial Advisory",
    "Human Capital",
}


def classify_sectors(title: str | None, description: str | None) -> list[str]:
    """Return list of sector tags based on keyword matching in title + description."""
    if not title and not description:
        return ["Unclassified"]

    text = f"{title or ''} {description or ''}".lower()
    matched: list[str] = []

    for tag, keywords in _SECTOR_RULES:
        for kw in keywords:
            if kw in text:
                matched.append(tag)
                break

    return matched if matched else ["Unclassified"]


def is_deloitte_relevant(sector_tags: list[str]) -> bool:
    """True if at least one tag is a Deloitte service line."""
    return any(t in DELOITTE_SECTORS for t in sector_tags)


def classify_opportunity(
    country: str | None,
    title: str | None,
    description: str | None,
) -> dict[str, str | bool]:
    """One-call classification: language group + sectors + relevance."""
    lang = classify_language_group(country)
    sectors = classify_sectors(title, description)
    relevant = is_deloitte_relevant(sectors)
    return {
        "language_group": lang,
        "sector_tags": ",".join(sectors),
        "deloitte_relevant": relevant,
    }
