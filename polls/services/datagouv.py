import csv
import io
from datetime import datetime

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from polls.models import (
    CurrentAverage,
    MonthlyAverage,
    PollObservation,
    SecondRoundAggregate,
    UpdateRun,
)
from polls.services.data_utils import (
    display_institute,
    get_or_create_candidate,
    normalize_institute,
    parse_date,
    parse_float,
    parse_int,
)

TABULAR_BASE = "https://tabular-api.data.gouv.fr/api"
DATAGOUV_DATASET_API = "https://www.data.gouv.fr/api/1/datasets"
USER_AGENT = "ElectionCenter/1.0 (+https://www.data.gouv.fr)"


class DataGouvError(RuntimeError):
    pass


def _get_json(url):
    response = requests.get(url, timeout=45, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    return response.json()


def _get_text(url):
    response = requests.get(url, timeout=90, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    response.encoding = response.encoding or "utf-8"
    return response.text


def fetch_dataset(slug):
    return _get_json(f"{DATAGOUV_DATASET_API}/{slug}/")


def discover_aggregated_resources():
    dataset = fetch_dataset(settings.DATASET_AGGREGATED_SLUG)
    wanted = {
        "current": "moyenne des sondages du premier tour",
        "monthly": "moyennes mensuelles",
        "latest": "derniers sondages publiés",
        "duels": "duels de second tour",
    }
    found = {}
    for resource in dataset.get("resources", []):
        title = (resource.get("title") or "").lower()
        for key, fragment in wanted.items():
            if fragment in title:
                found[key] = {
                    "id": resource.get("id"),
                    "title": resource.get("title"),
                    "url": resource.get("url"),
                    "format": resource.get("format"),
                }
    missing = sorted(set(wanted) - set(found))
    if missing:
        raise DataGouvError(f"Ressources data.gouv introuvables: {', '.join(missing)}")
    return {"dataset": {"id": dataset.get("id"), "title": dataset.get("title")}, "resources": found}


def discover_raw_resource():
    dataset = fetch_dataset(settings.DATASET_RAW_SLUG)
    resource = next(
        (r for r in dataset.get("resources", []) if (r.get("format") or "").lower() == "csv" and "polls" in (r.get("title") or "").lower()),
        None,
    )
    if not resource:
        raise DataGouvError("Ressource Polls.csv introuvable dans le jeu de données brut data.gouv")
    url = resource.get("url") or ""
    if "github.com" in url and "/blob/" in url:
        url = url.replace("https://github.com/", "https://raw.githubusercontent.com/").replace("/blob/", "/")
    return {
        "dataset": {"id": dataset.get("id"), "title": dataset.get("title")},
        "resource": {
            "id": resource.get("id"),
            "title": resource.get("title"),
            "url": url,
            "original_url": resource.get("url"),
            "format": resource.get("format"),
        },
    }


def fetch_tabular_rows(resource_id):
    rows = []
    page = 1
    while True:
        payload = _get_json(f"{TABULAR_BASE}/resources/{resource_id}/data/?page={page}&page_size=200")
        rows.extend(payload.get("data", []))
        if not (payload.get("links") or {}).get("next"):
            break
        page += 1
        if page > 100:
            raise DataGouvError(f"Pagination anormale pour la ressource {resource_id}")
    return rows


def fetch_raw_poll_rows(resource):
    resource_id = resource.get("id")
    try:
        rows = fetch_tabular_rows(resource_id)
        return rows, "api_tabulaire", None
    except requests.RequestException as exc:
        csv_text = _get_text(resource["url"])
        if csv_text.startswith("﻿"):
            csv_text = csv_text[1:]
        return parse_contexte_rows(csv_text), "csv_direct", str(exc)


def import_reference_rows(resources):
    counts = {}

    current_rows = fetch_tabular_rows(resources["current"]["id"])
    CurrentAverage.objects.all().delete()
    CurrentAverage.objects.bulk_create(
        [
            CurrentAverage(
                candidate=get_or_create_candidate(row.get("candidat")),
                rank=parse_int(row.get("rang")),
                average=parse_float(row.get("moyenne_intentions")) or 0,
                hypotheses_count=parse_int(row.get("hypotheses")),
                period_start=parse_date(row.get("periode_debut")) if row.get("periode_debut") else None,
                period_end=parse_date(row.get("periode_fin")) if row.get("periode_fin") else None,
            )
            for row in current_rows
        ]
    )
    counts["current"] = len(current_rows)

    monthly_rows = fetch_tabular_rows(resources["monthly"]["id"])
    MonthlyAverage.objects.all().delete()
    MonthlyAverage.objects.bulk_create(
        [
            MonthlyAverage(
                candidate=get_or_create_candidate(row.get("candidat")),
                month=str(row.get("mois") or "")[:7],
                average=parse_float(row.get("moyenne_intentions")) or 0,
                hypotheses_count=parse_int(row.get("hypotheses")),
            )
            for row in monthly_rows
            if row.get("mois")
        ]
    )
    counts["monthly"] = len(monthly_rows)

    duel_rows = fetch_tabular_rows(resources["duels"]["id"])
    SecondRoundAggregate.objects.all().delete()
    SecondRoundAggregate.objects.bulk_create(
        [
            SecondRoundAggregate(
                candidate_a=get_or_create_candidate(row.get("candidat_a")),
                candidate_b=get_or_create_candidate(row.get("candidat_b")),
                score_a=parse_float(row.get("score_a")) or 0,
                score_b=parse_float(row.get("score_b")) or 0,
                polls_count=parse_int(row.get("sondages")),
                last_poll_date=parse_date(row.get("dernier_sondage")) if row.get("dernier_sondage") else None,
                institutes=row.get("instituts") or "",
                period_start=parse_date(row.get("periode_debut")) if row.get("periode_debut") else None,
            )
            for row in duel_rows
        ]
    )
    counts["duels"] = len(duel_rows)

    latest_rows = fetch_tabular_rows(resources["latest"]["id"])
    counts["latest"] = len(latest_rows)
    return latest_rows, counts


def parse_contexte_rows(csv_text):
    return list(csv.DictReader(io.StringIO(csv_text)))


def _round_value(raw_value):
    value = str(raw_value or "").strip().lower()
    if value.startswith("2"):
        return PollObservation.ROUND_SECOND
    return PollObservation.ROUND_FIRST


def import_contexte_rows(rows, first_round_batches_to_replace=None):
    batches_to_replace = set(first_round_batches_to_replace or set())
    replaced_rows = 0
    objects = []
    first_round_batches = set()
    for row in rows:
        round_value = _round_value(row.get("tour"))
        end_date = parse_date(row.get("date_fin"))
        batch_key = (normalize_institute(display_institute(row.get("institut"))), end_date.isoformat() if end_date else "")
        if round_value == PollObservation.ROUND_FIRST and batch_key in batches_to_replace:
            replaced_rows += 1
            continue
        if round_value == PollObservation.ROUND_FIRST:
            first_round_batches.add(batch_key)
        objects.append(
            PollObservation(
                candidate=get_or_create_candidate(row.get("candidat")),
                source_dataset="contexte_polls",
                poll_external_id=str(row.get("numero_sondage") or ""),
                institute=display_institute(row.get("institut")),
                sponsor=row.get("commanditaire") or "",
                sample_size=parse_int(row.get("echantillon")),
                start_date=parse_date(row.get("date_debut")),
                end_date=end_date,
                round=round_value,
                hypothesis=row.get("hypothese") or "",
                intention=parse_float(row.get("intention_vote")) or 0,
                score_min=parse_float(row.get("score_min")),
                score_max=parse_float(row.get("score_max")),
                source_url="",
            )
        )
    PollObservation.objects.bulk_create(objects, batch_size=500)
    return len(objects), first_round_batches, replaced_rows


def import_latest_rows(rows, existing_first_round_batches):
    objects = []
    skipped_rows = 0
    skipped_batches = set()
    for row in rows:
        batch_key = (normalize_institute(display_institute(row.get("institut"))), str(row.get("fin") or ""))
        if batch_key in existing_first_round_batches:
            skipped_rows += 1
            skipped_batches.add(batch_key)
            continue
        objects.append(
            PollObservation(
                candidate=get_or_create_candidate(row.get("candidat")),
                source_dataset="tabular_latest",
                poll_external_id=str(row.get("hypothese") or ""),
                institute=display_institute(row.get("institut")),
                sponsor=row.get("commanditaire") or "",
                sample_size=parse_int(row.get("echantillon")),
                start_date=parse_date(row.get("debut")),
                end_date=parse_date(row.get("fin")),
                round=PollObservation.ROUND_FIRST,
                hypothesis=row.get("hypothese") or "",
                intention=parse_float(row.get("intentions")) or 0,
                score_min=None,
                score_max=None,
                source_url=row.get("source") or "",
            )
        )
    PollObservation.objects.bulk_create(objects, batch_size=500)
    return len(objects), skipped_rows, sorted(skipped_batches)


@transaction.atomic
def refresh_data(run=None):
    if run is None:
        run = UpdateRun.objects.create()
    started = timezone.now()
    aggregated = discover_aggregated_resources()
    raw_info = discover_raw_resource()

    PollObservation.objects.all().delete()
    latest_rows, reference_counts = import_reference_rows(aggregated["resources"])

    latest_batches = {
        (normalize_institute(display_institute(row.get("institut"))), str(row.get("fin") or ""))
        for row in latest_rows
    }
    raw_rows, raw_access_mode, raw_access_error = fetch_raw_poll_rows(raw_info["resource"])
    raw_count, first_round_batches, replaced_raw_rows = import_contexte_rows(raw_rows, latest_batches)
    latest_imported, latest_skipped, skipped_batches = import_latest_rows(latest_rows, first_round_batches)

    run.finished_at = timezone.now()
    run.status = "success"
    run.tabular_rows = sum(reference_counts.values())
    run.raw_rows = raw_count
    run.observations_rows = PollObservation.objects.count()
    run.resources = {
        "aggregated_dataset": aggregated["dataset"],
        "aggregated_resources": aggregated["resources"],
        "raw_dataset": raw_info["dataset"],
        "raw_resource": raw_info["resource"],
        "raw_access_mode": raw_access_mode,
        "raw_access_error": raw_access_error,
        "reference_counts": reference_counts,
        "raw_rows_replaced_by_tabular_priority": replaced_raw_rows,
        "latest_rows_imported_as_observations": latest_imported,
        "latest_rows_skipped_as_already_present": latest_skipped,
        "skipped_batches": skipped_batches,
        "duration_seconds": (run.finished_at - started).total_seconds(),
    }
    replacement_note = f" ({replaced_raw_rows} lignes historiques remplacées par la version API)" if replaced_raw_rows else ""
    run.message = (
        f"{run.observations_rows} observations importées, dont {raw_count} lignes historiques conservées{replacement_note} "
        f"et {latest_imported} lignes récentes issues de l'API tabulaire."
    )
    run.save()
    return run
