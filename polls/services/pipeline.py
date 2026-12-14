from django.utils import timezone

from polls.models import UpdateRun
from polls.services.analytics import compute_methodologies
from polls.services.datagouv import refresh_data
from polls.services.ml import train_and_predict


def run_full_refresh():
    run = UpdateRun.objects.create()
    prediction_run = None
    try:
        refresh_data(run)
        analytics_summary = compute_methodologies()
        prediction_run = train_and_predict()
        run.refresh_from_db()
        run.status = "success"
        run.finished_at = timezone.now()
        resources = dict(run.resources or {})
        resources["analytics"] = analytics_summary
        resources["prediction_run_id"] = prediction_run.id
        run.resources = resources
        run.message = (
            f"{run.message} Méthodologies calculées ({analytics_summary.get('metrics', 0)} métriques). "
            f"Modèle PyTorch entraîné sur {prediction_run.device}."
        )
        run.save()
    except Exception as exc:
        run.refresh_from_db()
        run.status = "error"
        run.finished_at = timezone.now()
        run.message = str(exc)
        run.save()
    return run, prediction_run
