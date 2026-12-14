from collections import defaultdict
from datetime import timedelta
import math

from django.db import transaction

from polls.models import CandidateMetric, PollObservation, TimeSeriesPoint

RECENT_WINDOW_DAYS = 45
TIME_HALF_LIFE_DAYS = 21.0
ROLLING_WINDOW_DAYS = 42
ROLLING_HORIZON_DAYS = 210


def _weighted_mean(rows, weight_func):
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        weight = max(float(weight_func(row)), 0.0)
        numerator += row.intention * weight
        denominator += weight
    return numerator / denominator if denominator else None


def _time_weight(end_date, reference_date):
    age = max((reference_date - end_date).days, 0)
    return 0.5 ** (age / TIME_HALF_LIFE_DAYS)


def _sample_weight(row):
    return max(float(row.sample_size or 0), 1.0)


def _linear_trend_per_30_days(rows):
    by_date = defaultdict(list)
    for row in rows:
        by_date[row.end_date].append(row.intention)
    points = sorted((day, sum(values) / len(values)) for day, values in by_date.items())
    if len(points) < 2:
        return 0.0
    first_day = points[0][0]
    xy = [((day - first_day).days, value) for day, value in points]
    mean_x = sum(x for x, _ in xy) / len(xy)
    mean_y = sum(y for _, y in xy) / len(xy)
    denominator = sum((x - mean_x) ** 2 for x, _ in xy)
    if not denominator:
        return 0.0
    slope_per_day = sum((x - mean_x) * (y - mean_y) for x, y in xy) / denominator
    return slope_per_day * 30.0


def _candidate_details(rows, value, reference_date):
    dates = [row.end_date for row in rows]
    institutes = sorted({row.institute for row in rows if row.institute})
    samples = [row.sample_size for row in rows if row.sample_size]
    hypotheses = len({(row.source_dataset, row.poll_external_id, row.hypothesis) for row in rows})
    return {
        "observations": len(rows),
        "hypotheses": hypotheses,
        "institutes": institutes,
        "institute_count": len(institutes),
        "oldest_date": min(dates).isoformat(),
        "newest_date": max(dates).isoformat(),
        "average_sample": round(sum(samples) / len(samples), 1) if samples else 0,
        "trend_30d": round(_linear_trend_per_30_days(rows), 2),
        "reference_date": reference_date.isoformat(),
        "value": round(value, 3),
    }


@transaction.atomic
def compute_methodologies():
    observations = list(
        PollObservation.objects.filter(round=PollObservation.ROUND_FIRST)
        .select_related("candidate")
        .order_by("end_date", "candidate__name")
    )
    CandidateMetric.objects.all().delete()
    TimeSeriesPoint.objects.all().delete()
    if not observations:
        return {"status": "empty", "candidates": 0, "observations": 0}

    reference_date = max(row.end_date for row in observations)
    window_start = reference_date - timedelta(days=RECENT_WINDOW_DAYS - 1)
    recent_rows = [row for row in observations if row.end_date >= window_start]

    by_candidate = defaultdict(list)
    for row in recent_rows:
        by_candidate[row.candidate_id].append(row)

    metric_objects = []
    methods = {
        "recent": lambda row: 1.0,
        "sample_weighted": _sample_weight,
        "time_weighted": lambda row: _time_weight(row.end_date, reference_date),
        "combined_weighted": lambda row: _sample_weight(row) * _time_weight(row.end_date, reference_date),
    }
    for candidate_id, rows in by_candidate.items():
        institute_count = len({row.institute for row in rows if row.institute})
        if len(rows) < 3 or institute_count < 2:
            continue
        candidate = rows[0].candidate
        for methodology, weight_func in methods.items():
            value = _weighted_mean(rows, weight_func)
            if value is None:
                continue
            metric_objects.append(
                CandidateMetric(
                    candidate=candidate,
                    methodology=methodology,
                    value=value,
                    details=_candidate_details(rows, value, reference_date),
                )
            )
    CandidateMetric.objects.bulk_create(metric_objects, batch_size=500)

    series_objects = []
    all_by_candidate = defaultdict(list)
    for row in observations:
        all_by_candidate[row.candidate_id].append(row)

    monthly = defaultdict(list)
    for row in observations:
        monthly[(row.candidate_id, row.end_date.strftime("%Y-%m"))].append(row)
    for (candidate_id, month), rows in sorted(monthly.items(), key=lambda item: (item[0][1], item[0][0])):
        candidate = rows[0].candidate
        mean_value = _weighted_mean(rows, lambda row: 1.0)
        sample_value = _weighted_mean(rows, _sample_weight)
        for methodology, value in (("monthly_mean", mean_value), ("monthly_sample_weighted", sample_value)):
            if value is not None:
                series_objects.append(
                    TimeSeriesPoint(
                        candidate=candidate,
                        methodology=methodology,
                        period=month,
                        value=value,
                        observations_count=len(rows),
                        weight_total=sum(_sample_weight(row) for row in rows),
                    )
                )

    rolling_start = max(min(row.end_date for row in observations), reference_date - timedelta(days=ROLLING_HORIZON_DAYS))
    anchors = []
    cursor = rolling_start
    while cursor <= reference_date:
        anchors.append(cursor)
        cursor += timedelta(days=7)
    if anchors and anchors[-1] != reference_date:
        anchors.append(reference_date)

    for candidate_id, rows in all_by_candidate.items():
        candidate = rows[0].candidate
        rows = sorted(rows, key=lambda row: row.end_date)
        for anchor in anchors:
            window_start = anchor - timedelta(days=ROLLING_WINDOW_DAYS)
            window_rows = [row for row in rows if window_start < row.end_date <= anchor]
            if len(window_rows) < 2:
                continue
            value = _weighted_mean(window_rows, lambda row: _time_weight(row.end_date, anchor))
            if value is None:
                continue
            series_objects.append(
                TimeSeriesPoint(
                    candidate=candidate,
                    methodology="rolling_time_weighted",
                    period=anchor.isoformat(),
                    value=value,
                    observations_count=len(window_rows),
                    weight_total=sum(_time_weight(row.end_date, anchor) for row in window_rows),
                )
            )

    TimeSeriesPoint.objects.bulk_create(series_objects, batch_size=1000)
    return {
        "status": "success",
        "candidates": len(by_candidate),
        "observations": len(observations),
        "recent_observations": len(recent_rows),
        "reference_date": reference_date.isoformat(),
        "window_start": window_start.isoformat(),
        "metrics": len(metric_objects),
        "series_points": len(series_objects),
    }
