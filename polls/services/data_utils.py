import re
import unicodedata
from datetime import date

from django.utils.text import slugify

from polls.models import Candidate


CANONICAL_NAMES = {
    "NATHALIE ARTHAUD": "Nathalie Arthaud",
    "JEANLUC MELENCHON": "Jean-Luc Mélenchon",
    "ERIC ZEMMOUR": "Éric Zemmour",
    "FABIEN ROUSSEL": "Fabien Roussel",
    "NICOLAS DUPONTAIGNAN": "Nicolas Dupont-Aignan",
    "BRUNO RETAILLEAU": "Bruno Retailleau",
    "MARINE TONDELIER": "Marine Tondelier",
    "RAPHAEL GLUCKSMANN": "Raphaël Glucksmann",
    "MARINE LE PEN": "Marine Le Pen",
    "EDOUARD PHILIPPE": "Édouard Philippe",
    "GABRIEL ATTAL": "Gabriel Attal",
    "JORDAN BARDELLA": "Jordan Bardella",
    "DOMINIQUE DE VILLEPIN": "Dominique de Villepin",
    "DAVID LISNARD": "David Lisnard",
    "FRANCOIS HOLLANDE": "François Hollande",
    "OLIVIER FAURE": "Olivier Faure",
    "FRANCOIS RUFFIN": "François Ruffin",
    "TEDDY RINER": "Teddy Riner",
    "PHILIPPE POUTOU": "Philippe Poutou",
    "LAURENT WAUQUIEZ": "Laurent Wauquiez",
    "NATACHA POLONY": "Natacha Polony",
    "SARAH KNAFO": "Sarah Knafo",
    "GERALD DARMANIN": "Gérald Darmanin",
    "KARIM BOUAMRANE": "Karim Bouamrane",
    "XAVIER BERTRAND": "Xavier Bertrand",
    "SEBASTIEN LECORNU": "Sébastien Lecornu",
    "SEGOLENE ROYAL": "Ségolène Royal",
    "BRUNO LE MAIRE": "Bruno Le Maire",
    "CHRISTINE LAGARDE": "Christine Lagarde",
    "FRANCOIS ASSELINEAU": "François Asselineau",
    "PHILIPPE DE VILLIERS": "Philippe de Villiers",
    "FRANCOIS BAYROU": "François Bayrou",
    "EMMANUEL MAUREL": "Emmanuel Maurel",
    "JEROME GUEDJ": "Jérôme Guedj",
}


CANONICAL_INSTITUTES = {
    "ELABE": "ELABE",
    "IFOP": "IFOP",
    "TOLUNA": "Harris Interactive",
    "TOLUNAHARRISINTERACTIVE": "Harris Interactive",
    "HARRISINTERACTIVE": "Harris Interactive",
    "OPINIONWAY": "OpinionWay",
    "ODOXA": "ODOXA",
    "YOUGOV": "YouGov",
    "CLUSTER17": "Cluster17",
    "IPSOS": "Ipsos",
    "IPSOSBVA": "Ipsos",
    "VERIAN": "Verian",
}


def strip_accents(value):
    return "".join(ch for ch in unicodedata.normalize("NFKD", value) if not unicodedata.combining(ch))


def normalize_name(value):
    value = strip_accents(str(value or "")).upper()
    value = re.sub(r"[^A-Z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def normalize_compact(value):
    return normalize_name(value).replace(" ", "")


def normalize_institute(value):
    return normalize_compact(value)


def display_name(value):
    compact = normalize_compact(value)
    canonical_lookup = {normalize_compact(key): label for key, label in CANONICAL_NAMES.items()}
    if compact in canonical_lookup:
        return canonical_lookup[compact]
    words = []
    lowercase_words = {"de", "du", "des", "la", "le"}
    for word in str(value).strip().lower().split():
        parts = []
        for part in word.split("-"):
            if part in lowercase_words:
                parts.append(part)
            else:
                parts.append(part.capitalize())
        words.append("-".join(parts))
    return " ".join(words)


def display_institute(value):
    key = normalize_compact(value)
    return CANONICAL_INSTITUTES.get(key, str(value or "").strip())


def candidate_key(value):
    return normalize_compact(value)


def parse_float(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = str(value).strip().replace("%", "").replace("\u202f", "").replace(" ", "").replace(",", ".")
    if not cleaned:
        return None
    return float(cleaned)


def parse_int(value, default=0):
    number = parse_float(value)
    return default if number is None else int(round(number))


def parse_date(value):
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


def get_or_create_candidate(name):
    key = candidate_key(name)
    candidate = Candidate.objects.filter(normalized_name=key).first()
    preferred = display_name(name)
    if candidate:
        if candidate.name != preferred and (candidate.name.isupper() or not candidate.name):
            candidate.name = preferred
            candidate.save(update_fields=["name"])
        return candidate

    base_slug = slugify(preferred) or slugify(key.lower()) or "candidat"
    slug = base_slug
    index = 2
    while Candidate.objects.filter(slug=slug).exists():
        slug = f"{base_slug}-{index}"
        index += 1
    return Candidate.objects.create(slug=slug, name=preferred, normalized_name=key)
