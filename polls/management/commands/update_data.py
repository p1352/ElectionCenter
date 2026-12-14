from django.core.management.base import BaseCommand

from polls.services.pipeline import run_full_refresh


class Command(BaseCommand):
    help = "Importe les données data.gouv, calcule les méthodologies et entraîne les modèles PyTorch."

    def handle(self, *args, **options):
        run, prediction_run = run_full_refresh()
        if run.status == "success":
            self.stdout.write(self.style.SUCCESS(run.message))
            if prediction_run and prediction_run.winner:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Projection: {prediction_run.finalist_a} / {prediction_run.finalist_b} — vainqueur {prediction_run.winner}"
                    )
                )
        else:
            self.stderr.write(self.style.ERROR(run.message))
            raise SystemExit(1)
