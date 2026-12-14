from django.db import models
from django.utils import timezone


class Candidate(models.Model):
    slug = models.SlugField(max_length=120, unique=True)
    name = models.CharField(max_length=160)
    normalized_name = models.CharField(max_length=220, unique=True)
    party = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class UpdateRun(models.Model):
    STATUS_CHOICES = [
        ("running", "En cours"),
        ("success", "Succès"),
        ("error", "Erreur"),
    ]
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="running")
    message = models.TextField(blank=True)
    tabular_rows = models.PositiveIntegerField(default=0)
    raw_rows = models.PositiveIntegerField(default=0)
    observations_rows = models.PositiveIntegerField(default=0)
    resources = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"Mise à jour {self.started_at:%d/%m/%Y %H:%M} ({self.status})"


class PollObservation(models.Model):
    ROUND_FIRST = "1er"
    ROUND_SECOND = "2nd"
    ROUND_CHOICES = [(ROUND_FIRST, "Premier tour"), (ROUND_SECOND, "Second tour")]

    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="observations")
    source_dataset = models.CharField(max_length=80)
    poll_external_id = models.CharField(max_length=120)
    institute = models.CharField(max_length=120)
    sponsor = models.CharField(max_length=240, blank=True)
    sample_size = models.PositiveIntegerField(default=0)
    start_date = models.DateField()
    end_date = models.DateField()
    round = models.CharField(max_length=8, choices=ROUND_CHOICES)
    hypothesis = models.CharField(max_length=240)
    intention = models.FloatField()
    score_min = models.FloatField(null=True, blank=True)
    score_max = models.FloatField(null=True, blank=True)
    source_url = models.URLField(max_length=700, blank=True)
    imported_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source_dataset", "poll_external_id", "round", "hypothesis", "candidate"],
                name="unique_poll_candidate_observation",
            )
        ]
        indexes = [
            models.Index(fields=["round", "end_date"]),
            models.Index(fields=["candidate", "round", "end_date"]),
            models.Index(fields=["source_dataset", "end_date"]),
        ]
        ordering = ["-end_date", "candidate__name"]

    def __str__(self):
        return f"{self.candidate} — {self.intention:.1f}% ({self.end_date})"


class CurrentAverage(models.Model):
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE)
    rank = models.PositiveIntegerField()
    average = models.FloatField()
    hypotheses_count = models.PositiveIntegerField(default=0)
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    imported_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["rank"]


class MonthlyAverage(models.Model):
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE)
    month = models.CharField(max_length=7)
    average = models.FloatField()
    hypotheses_count = models.PositiveIntegerField(default=0)
    imported_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["month", "candidate__name"]
        constraints = [models.UniqueConstraint(fields=["candidate", "month"], name="unique_candidate_month_average")]


class SecondRoundAggregate(models.Model):
    candidate_a = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="duels_as_a")
    candidate_b = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="duels_as_b")
    score_a = models.FloatField()
    score_b = models.FloatField()
    polls_count = models.PositiveIntegerField(default=0)
    last_poll_date = models.DateField(null=True, blank=True)
    institutes = models.CharField(max_length=500, blank=True)
    period_start = models.DateField(null=True, blank=True)
    imported_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-polls_count", "-last_poll_date"]


class CandidateMetric(models.Model):
    METHODOLOGIES = [
        ("recent", "Plus récents"),
        ("sample_weighted", "Pondération par l'échantillon"),
        ("time_weighted", "Pondération temporelle"),
        ("combined_weighted", "Pondération combinée"),
    ]
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE)
    methodology = models.CharField(max_length=40, choices=METHODOLOGIES)
    value = models.FloatField()
    details = models.JSONField(default=dict, blank=True)
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["candidate", "methodology"], name="unique_candidate_methodology_metric")]
        ordering = ["methodology", "-value"]


class TimeSeriesPoint(models.Model):
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE)
    methodology = models.CharField(max_length=40)
    period = models.CharField(max_length=16)
    value = models.FloatField()
    observations_count = models.PositiveIntegerField(default=0)
    weight_total = models.FloatField(default=0)
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["candidate", "methodology", "period"], name="unique_candidate_methodology_period")]
        ordering = ["methodology", "period", "candidate__name"]


class PredictionRun(models.Model):
    created_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=30, default="success")
    device = models.CharField(max_length=40)
    cuda_available = models.BooleanField(default=False)
    torch_version = models.CharField(max_length=40)
    finalist_a = models.ForeignKey(Candidate, null=True, blank=True, on_delete=models.SET_NULL, related_name="finalist_a_runs")
    finalist_b = models.ForeignKey(Candidate, null=True, blank=True, on_delete=models.SET_NULL, related_name="finalist_b_runs")
    winner = models.ForeignKey(Candidate, null=True, blank=True, on_delete=models.SET_NULL, related_name="winner_runs")
    winner_probability = models.FloatField(null=True, blank=True)
    training_metrics = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        if self.winner:
            return f"Prédiction du {self.created_at:%d/%m/%Y %H:%M}: {self.winner}"
        return f"Prédiction du {self.created_at:%d/%m/%Y %H:%M}"


class CandidatePrediction(models.Model):
    run = models.ForeignKey(PredictionRun, on_delete=models.CASCADE, related_name="candidate_predictions")
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE)
    first_round_raw = models.FloatField()
    first_round_normalized = models.FloatField()
    first_round_rank = models.PositiveIntegerField()
    qualification_probability = models.FloatField(default=0)
    pairwise_strength = models.FloatField(default=0)
    is_finalist = models.BooleanField(default=False)
    is_winner = models.BooleanField(default=False)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["first_round_rank"]
        constraints = [models.UniqueConstraint(fields=["run", "candidate"], name="unique_run_candidate_prediction")]
