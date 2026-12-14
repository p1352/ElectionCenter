from django.contrib import admin

from polls.models import (
    Candidate,
    CandidateMetric,
    CandidatePrediction,
    CurrentAverage,
    MonthlyAverage,
    PollObservation,
    PredictionRun,
    SecondRoundAggregate,
    TimeSeriesPoint,
    UpdateRun,
)


@admin.register(Candidate)
class CandidateAdmin(admin.ModelAdmin):
    list_display = ("name", "party")
    search_fields = ("name", "normalized_name")


@admin.register(PollObservation)
class PollObservationAdmin(admin.ModelAdmin):
    list_display = ("candidate", "intention", "round", "institute", "end_date", "source_dataset")
    list_filter = ("round", "institute", "source_dataset", "end_date")
    search_fields = ("candidate__name", "hypothesis", "poll_external_id")


@admin.register(UpdateRun)
class UpdateRunAdmin(admin.ModelAdmin):
    list_display = ("started_at", "status", "observations_rows", "tabular_rows", "raw_rows")
    list_filter = ("status",)


@admin.register(PredictionRun)
class PredictionRunAdmin(admin.ModelAdmin):
    list_display = ("created_at", "winner", "finalist_a", "finalist_b", "device")
    list_filter = ("device", "cuda_available")


admin.site.register(CurrentAverage)
admin.site.register(MonthlyAverage)
admin.site.register(SecondRoundAggregate)
admin.site.register(CandidateMetric)
admin.site.register(TimeSeriesPoint)
admin.site.register(CandidatePrediction)
