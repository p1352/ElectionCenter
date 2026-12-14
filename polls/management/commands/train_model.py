from django.core.management.base import BaseCommand

from polls.services.ml import train_and_predict


class Command(BaseCommand):
    help = "Réentraîne les modèles PyTorch à partir des observations déjà importées."

    def handle(self, *args, **options):
        run = train_and_predict()
        self.stdout.write(self.style.SUCCESS(f"Modèle entraîné sur {run.device}; vainqueur projeté: {run.winner}"))
