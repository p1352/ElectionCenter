from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from polls.models import (
    CandidateMetric,
    CurrentAverage,
    MonthlyAverage,
    PollObservation,
    PredictionRun,
    SecondRoundAggregate,
    TimeSeriesPoint,
    UpdateRun,
)
from polls.services.pipeline import run_full_refresh

METHODOLOGY_LABELS = {
    "recent": "Plus récents",
    "sample_weighted": "Pondération par l'échantillon",
    "time_weighted": "Pondération temporelle",
    "combined_weighted": "Pondération combinée",
}

METHODOLOGY_DESCRIPTIONS = {
    "recent": "Moyenne non pondérée des intentions observées sur les 45 derniers jours disponibles (minimum 3 observations et 2 instituts).",
    "sample_weighted": "Chaque observation est pondérée par la taille de l'échantillon du sondage (minimum 3 observations et 2 instituts).",
    "time_weighted": "Chaque observation reçoit un poids exponentiellement décroissant : demi-vie de 21 jours (minimum 3 observations et 2 instituts).",
    "combined_weighted": "Produit de la pondération par l'échantillon et de la pondération temporelle (minimum 3 observations et 2 instituts).",
}


def dashboard(request):
    return render(request, "polls/dashboard.html")


def _round(value, digits=2):
    if value is None:
        return None
    return round(float(value), digits)


def _serialize_update(run):
    if not run:
        return None
    return {
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "status": run.status,
        "message": run.message,
        "tabular_rows": run.tabular_rows,
        "raw_rows": run.raw_rows,
        "observations_rows": run.observations_rows,
        "resources": run.resources,
    }


def _serialize_prediction(run):
    if not run:
        return None
    predictions = []
    for item in run.candidate_predictions.select_related("candidate").all():
        predictions.append(
            {
                "candidate": item.candidate.name,
                "first_round_raw": _round(item.first_round_raw),
                "first_round_normalized": _round(item.first_round_normalized),
                "first_round_rank": item.first_round_rank,
                "qualification_probability": _round(item.qualification_probability),
                "pairwise_strength": _round(item.pairwise_strength),
                "is_finalist": item.is_finalist,
                "is_winner": item.is_winner,
                "details": item.details,
            }
        )
    return {
        "created_at": run.created_at.isoformat(),
        "status": run.status,
        "device": run.device,
        "cuda_available": run.cuda_available,
        "torch_version": run.torch_version,
        "finalists": [
            {"name": run.finalist_a.name, "id": run.finalist_a.id} if run.finalist_a else None,
            {"name": run.finalist_b.name, "id": run.finalist_b.id} if run.finalist_b else None,
        ],
        "winner": {"name": run.winner.name, "id": run.winner.id} if run.winner else None,
        "winner_probability": _round(run.winner_probability),
        "training_metrics": run.training_metrics,
        "notes": run.notes,
        "candidates": predictions,
    }


def _serialize_methodologies():
    payload = {}
    for key, label in METHODOLOGY_LABELS.items():
        rows = []
        metrics = CandidateMetric.objects.filter(methodology=key).select_related("candidate").order_by("-value")[:18]
        for metric in metrics:
            rows.append(
                {
                    "candidate": metric.candidate.name,
                    "value": _round(metric.value),
                    "details": metric.details,
                }
            )
        payload[key] = {"label": label, "description": METHODOLOGY_DESCRIPTIONS[key], "rows": rows}
    return payload


def _serialize_series():
    top_candidate_ids = list(
        CandidateMetric.objects.filter(methodology="combined_weighted")
        .order_by("-value")
        .values_list("candidate_id", flat=True)[:8]
    )
    if not top_candidate_ids:
        top_candidate_ids = list(
            CandidateMetric.objects.filter(methodology="recent").order_by("-value").values_list("candidate_id", flat=True)[:8]
        )
    payload = {}
    for methodology in ["monthly_mean", "monthly_sample_weighted", "rolling_time_weighted"]:
        grouped = {}
        points = (
            TimeSeriesPoint.objects.filter(methodology=methodology, candidate_id__in=top_candidate_ids)
            .select_related("candidate")
            .order_by("period")
        )
        for point in points:
            grouped.setdefault(point.candidate.name, []).append(
                {
                    "period": point.period,
                    "value": _round(point.value),
                    "observations": point.observations_count,
                }
            )
        payload[methodology] = grouped
    return payload


def _serialize_reference_data():
    current = [
        {
            "rank": row.rank,
            "candidate": row.candidate.name,
            "average": _round(row.average),
            "hypotheses": row.hypotheses_count,
            "period_start": row.period_start.isoformat() if row.period_start else None,
            "period_end": row.period_end.isoformat() if row.period_end else None,
        }
        for row in CurrentAverage.objects.select_related("candidate").all()
    ]
    monthly = {}
    for row in MonthlyAverage.objects.select_related("candidate").order_by("month"):
        monthly.setdefault(row.candidate.name, []).append(
            {"month": row.month, "average": _round(row.average), "hypotheses": row.hypotheses_count}
        )
    duels = [
        {
            "candidate_a": row.candidate_a.name,
            "score_a": _round(row.score_a),
            "candidate_b": row.candidate_b.name,
            "score_b": _round(row.score_b),
            "polls_count": row.polls_count,
            "last_poll_date": row.last_poll_date.isoformat() if row.last_poll_date else None,
            "institutes": row.institutes,
        }
        for row in SecondRoundAggregate.objects.select_related("candidate_a", "candidate_b").all()
    ]
    return {"current": current, "monthly": monthly, "duels": duels}


def _dashboard_payload():
    last_update = UpdateRun.objects.first()
    prediction = PredictionRun.objects.filter(status="success").first()
    return {
        "app": "ElectionCenter",
        "generated_at": last_update.finished_at.isoformat() if last_update and last_update.finished_at else None,
        "election": {
            "first_round": settings.ELECTION_FIRST_ROUND_DATE,
            "second_round": settings.ELECTION_SECOND_ROUND_DATE,
        },
        "last_update": _serialize_update(last_update),
        "prediction": _serialize_prediction(prediction),
        "methodologies": _serialize_methodologies(),
        "series": _serialize_series(),
        "reference": _serialize_reference_data(),
        "counts": {
            "candidates_with_metrics": CandidateMetric.objects.values("candidate").distinct().count(),
            "observations": PollObservation.objects.count(),
            "first_round_observations": PollObservation.objects.filter(round=PollObservation.ROUND_FIRST).count(),
            "second_round_observations": PollObservation.objects.filter(round=PollObservation.ROUND_SECOND).count(),
        },
    }


@require_GET
def dashboard_data(request):
    return JsonResponse(_dashboard_payload())


@require_POST
def update_data(request):
    run, prediction_run = run_full_refresh()
    payload = _dashboard_payload()
    payload["update_result"] = {
        "status": run.status,
        "message": run.message,
        "prediction_status": prediction_run.status if prediction_run else None,
    }
    return JsonResponse(payload, status=200 if run.status == "success" else 500)
