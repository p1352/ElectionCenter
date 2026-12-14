import math
import random
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import torch
from django.conf import settings
from django.db import transaction

from polls.models import (
    CandidatePrediction,
    CurrentAverage,
    PollObservation,
    PredictionRun,
    SecondRoundAggregate,
)

ARTIFACT_PATH = Path(settings.BASE_DIR) / "artifacts" / "election_model.pt"
PAIR_MODEL_FEATURES = (10, 11)
FIRST_ROUND_DATE = date.fromisoformat(settings.ELECTION_FIRST_ROUND_DATE)
SECOND_ROUND_DATE = date.fromisoformat(settings.ELECTION_SECOND_ROUND_DATE)


class TrainingError(RuntimeError):
    pass


class FirstRoundNet(torch.nn.Module):
    def __init__(self, candidate_count, numeric_dim, embedding_dim=6):
        super().__init__()
        self.embedding = torch.nn.Embedding(candidate_count, embedding_dim)
        torch.nn.init.zeros_(self.embedding.weight)
        self.network = torch.nn.Sequential(
            torch.nn.Linear(numeric_dim + embedding_dim, 64),
            torch.nn.ReLU(),
            torch.nn.Dropout(0.10),
            torch.nn.Linear(64, 32),
            torch.nn.ReLU(),
            torch.nn.Linear(32, 1),
        )

    def forward(self, numeric, candidate_index):
        embedded = self.embedding(candidate_index)
        return self.network(torch.cat([numeric, embedded], dim=1))


class SecondRoundNet(torch.nn.Module):
    def __init__(self, candidate_count, numeric_dim, embedding_dim=2):
        super().__init__()
        self.embedding = torch.nn.Embedding(candidate_count, embedding_dim)
        torch.nn.init.zeros_(self.embedding.weight)
        self.embedding.weight.requires_grad_(False)
        self.network = torch.nn.Sequential(
            torch.nn.Linear(numeric_dim + embedding_dim * 2, 12),
            torch.nn.ReLU(),
            torch.nn.Linear(12, 1),
        )

    def forward(self, numeric, candidate_indices):
        embedded_a = self.embedding(candidate_indices[:, 0])
        embedded_b = self.embedding(candidate_indices[:, 1])
        return torch.sigmoid(self.network(torch.cat([numeric, embedded_a, embedded_b], dim=1)))


def _clip(value, low, high):
    return max(low, min(high, value))


def _time_weight(end_date, reference_date, half_life=30.0):
    age = max((reference_date - end_date).days, 0)
    return 0.5 ** (age / half_life)


def _weighted_mean(rows, reference_date):
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        weight = _time_weight(row.end_date, reference_date) * math.sqrt(max(row.sample_size, 1))
        numerator += row.intention * weight
        denominator += weight
    return numerator / denominator if denominator else 0.0


def _daily_points(rows):
    by_date = defaultdict(list)
    for row in rows:
        by_date[row.end_date].append(row.intention)
    return sorted((day, sum(values) / len(values)) for day, values in by_date.items())


def _trend_per_30_days(rows):
    points = _daily_points(rows)
    if len(points) < 2:
        return 0.0
    first = points[0][0]
    xy = [((day - first).days, value) for day, value in points]
    mean_x = sum(x for x, _ in xy) / len(xy)
    mean_y = sum(y for _, y in xy) / len(xy)
    denominator = sum((x - mean_x) ** 2 for x, _ in xy)
    if denominator == 0:
        return 0.0
    return 30.0 * sum((x - mean_x) * (y - mean_y) for x, y in xy) / denominator


def _volatility(rows):
    values = [row.intention for row in rows]
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def candidate_state(series, as_of_date, window_days=120):
    start = as_of_date - timedelta(days=window_days)
    rows = [row for row in series if start <= row.end_date < as_of_date]
    if not rows:
        return {
            "mean": 0.0,
            "trend": 0.0,
            "volatility": 0.0,
            "count": 0,
            "recency_days": 90,
            "average_sample": 0.0,
            "has_history": 0.0,
        }
    latest = max(row.end_date for row in rows)
    samples = [row.sample_size for row in rows if row.sample_size]
    return {
        "mean": _weighted_mean(rows, as_of_date),
        "trend": _trend_per_30_days(rows),
        "volatility": _volatility(rows),
        "count": len(rows),
        "recency_days": max((as_of_date - latest).days, 0),
        "average_sample": sum(samples) / len(samples) if samples else 0.0,
        "has_history": 1.0,
    }


def _state_vector(state):
    return [
        _clip(state["mean"] / 50.0, 0.0, 1.5),
        _clip(state["trend"] / 10.0, -2.0, 2.0),
        _clip(state["volatility"] / 10.0, 0.0, 2.0),
        _clip(math.log1p(state["count"]) / 3.0, 0.0, 1.5),
        _clip(state["recency_days"] / 90.0, 0.0, 1.0),
        state["has_history"],
    ]


def _first_round_features(row, series, as_of_date, hypothesis_sizes):
    state = candidate_state(series[row.candidate_id], row.end_date, 120)
    key = (row.source_dataset, row.poll_external_id, row.hypothesis)
    hypothesis_size = hypothesis_sizes.get(key, 10)
    return [
        _clip((FIRST_ROUND_DATE - row.end_date).days / 500.0, -1.0, 2.0),
        *_state_vector(state),
        _clip(math.log(max(row.sample_size, 1)) / 8.0, 0.0, 1.5),
        _clip(hypothesis_size / 18.0, 0.0, 1.2),
    ]


def _first_round_inference_features(candidate_id, series, as_of_date, typical_hypothesis_size):
    state = candidate_state(series[candidate_id], as_of_date + timedelta(days=1), 120)
    rows = series[candidate_id]
    recent = [row for row in rows if row.end_date >= as_of_date - timedelta(days=120)]
    average_sample = sum(row.sample_size for row in recent if row.sample_size) / max(sum(1 for row in recent if row.sample_size), 1)
    return [
        _clip((FIRST_ROUND_DATE - as_of_date).days / 500.0, -1.0, 2.0),
        *_state_vector(state),
        _clip(math.log(max(average_sample, 1)) / 8.0, 0.0, 1.5),
        _clip(typical_hypothesis_size / 18.0, 0.0, 1.2),
    ], state


def _pair_features(candidate_a_id, candidate_b_id, series, as_of_date, round_date, score_overrides=None):
    state_a = candidate_state(series[candidate_a_id], as_of_date, 120)
    state_b = candidate_state(series[candidate_b_id], as_of_date, 120)
    if score_overrides:
        if candidate_a_id in score_overrides:
            state_a = dict(state_a, mean=score_overrides[candidate_a_id])
        if candidate_b_id in score_overrides:
            state_b = dict(state_b, mean=score_overrides[candidate_b_id])

    def compact_state(state):
        return [
            _clip(state["mean"] / 50.0, 0.0, 1.5),
            _clip(state["volatility"] / 10.0, 0.0, 2.0),
            _clip(math.log1p(state["count"]) / 3.0, 0.0, 1.5),
            _clip(state["recency_days"] / 90.0, 0.0, 1.0),
            state["has_history"],
        ]

    vector = [
        *compact_state(state_a),
        *compact_state(state_b),
        _clip((state_a["mean"] - state_b["mean"]) / 20.0, -2.0, 2.0),
        _clip((round_date - as_of_date).days / 500.0, -1.0, 2.0),
    ]
    return vector, state_a, state_b


def load_direct_duel_references():
    references = {}
    for row in SecondRoundAggregate.objects.select_related("candidate_a", "candidate_b").all():
        total = row.score_a + row.score_b
        if total <= 0:
            continue
        key = frozenset((row.candidate_a_id, row.candidate_b_id))
        references[key] = {
            "candidate_a_id": row.candidate_a_id,
            "candidate_b_id": row.candidate_b_id,
            "probability_a": row.score_a / total,
            "polls_count": row.polls_count,
            "last_poll_date": row.last_poll_date.isoformat() if row.last_poll_date else None,
            "weight": min(max(row.polls_count, 0) / 8.0, 1.0),
        }
    return references


def direct_duel_probability(references, candidate_id, opponent_id):
    reference = references.get(frozenset((candidate_id, opponent_id)))
    if not reference:
        return None, 0.0, None
    probability = (
        reference["probability_a"]
        if reference["candidate_a_id"] == candidate_id
        else 1.0 - reference["probability_a"]
    )
    return probability, reference["weight"], reference


def blend_with_direct_duel(references, candidate_id, opponent_id, model_probability):
    direct_probability, weight, reference = direct_duel_probability(references, candidate_id, opponent_id)
    if direct_probability is None:
        return model_probability, None, 0.0, None
    return (1.0 - weight) * model_probability + weight * direct_probability, direct_probability, weight, reference


def _standardize(values, mean, std):
    return (values - mean) / std


def _fit_model(model, x_numeric, x_categories, y, train_indices, device, epochs, lr=0.01, weight_decay=1e-4):
    model = model.to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=weight_decay)
    train_index = torch.tensor(train_indices, dtype=torch.long, device=device)
    x_num_train = x_numeric[train_index]
    x_cat_train = x_categories[train_index]
    y_train = y[train_index]
    batch_size = min(256, max(32, len(train_indices)))
    for _ in range(epochs):
        model.train()
        permutation = torch.randperm(x_num_train.shape[0], device=device)
        for start in range(0, x_num_train.shape[0], batch_size):
            batch = permutation[start : start + batch_size]
            optimizer.zero_grad(set_to_none=True)
            prediction = model(x_num_train[batch], x_cat_train[batch])
            loss = torch.nn.functional.mse_loss(prediction, y_train[batch]) if y.ndim == 2 and y.shape[1] == 1 and not isinstance(model, SecondRoundNet) else torch.nn.functional.binary_cross_entropy(prediction, y_train[batch])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
    return model


def _evaluate_regression(model, x_numeric, x_categories, y, indices):
    if not indices:
        return {"mae_pp": None, "rmse_pp": None}
    index = torch.tensor(indices, dtype=torch.long, device=x_numeric.device)
    model.eval()
    with torch.no_grad():
        prediction = model(x_numeric[index], x_categories[index])
        error = (prediction - y[index]) * 50.0
        mae = error.abs().mean().item()
        rmse = torch.sqrt((error**2).mean()).item()
    return {"mae_pp": round(mae, 3), "rmse_pp": round(rmse, 3)}


def _regression_errors(model, x_numeric, x_categories, y, indices):
    if not indices:
        return []
    index = torch.tensor(indices, dtype=torch.long, device=x_numeric.device)
    model.eval()
    with torch.no_grad():
        prediction = model(x_numeric[index], x_categories[index])
        error = ((y[index] - prediction) * 50.0).squeeze(1).detach().cpu().tolist()
    return [float(value) for value in error]


def _evaluate_classification(model, x_numeric, x_categories, y, indices):
    if not indices:
        return {"log_loss": None, "accuracy": None}
    index = torch.tensor(indices, dtype=torch.long, device=x_numeric.device)
    model.eval()
    with torch.no_grad():
        probability = model(x_numeric[index], x_categories[index]).clamp(1e-6, 1 - 1e-6)
        target = y[index]
        loss = torch.nn.functional.binary_cross_entropy(probability, target).item()
        accuracy = (((probability >= 0.5).float() == (target >= 0.5).float()).float().mean()).item()
    return {"log_loss": round(loss, 4), "accuracy": round(accuracy, 4)}


def _split_indices(rows, train_fraction=0.85):
    dates = sorted({row.end_date for row in rows})
    if len(dates) < 3:
        return list(range(len(rows))), []
    cutoff_position = max(1, min(len(dates) - 1, int(len(dates) * train_fraction)))
    cutoff = dates[cutoff_position]
    train = [index for index, row in enumerate(rows) if row.end_date < cutoff]
    validation = [index for index, row in enumerate(rows) if row.end_date >= cutoff]
    if not train or not validation:
        return list(range(len(rows))), []
    return train, validation


def _make_scaler(x_numeric, train_indices):
    if not train_indices:
        train_indices = list(range(x_numeric.shape[0]))
    index = torch.tensor(train_indices, dtype=torch.long, device=x_numeric.device)
    train = x_numeric[index]
    mean = train.mean(dim=0, keepdim=True)
    std = train.std(dim=0, keepdim=True, unbiased=False).clamp_min(1e-5)
    return mean, std


def _build_data():
    first_rows = list(
        PollObservation.objects.filter(round=PollObservation.ROUND_FIRST)
        .select_related("candidate")
        .order_by("end_date", "id")
    )
    second_rows = list(
        PollObservation.objects.filter(round=PollObservation.ROUND_SECOND)
        .select_related("candidate")
        .order_by("end_date", "id")
    )
    if len(first_rows) < 100:
        raise TrainingError(f"Historique de premier tour insuffisant ({len(first_rows)} lignes)")
    if len(second_rows) < 20:
        raise TrainingError(f"Historique de second tour insuffisant ({len(second_rows)} lignes)")

    candidates = sorted({row.candidate for row in first_rows + second_rows}, key=lambda candidate: candidate.name)
    candidate_index = {candidate.id: index for index, candidate in enumerate(candidates)}
    candidate_by_id = {candidate.id: candidate for candidate in candidates}

    series = defaultdict(list)
    for row in first_rows:
        series[row.candidate_id].append(row)
    for rows in series.values():
        rows.sort(key=lambda row: (row.end_date, row.id))

    hypothesis_sizes = defaultdict(set)
    for row in first_rows:
        hypothesis_sizes[(row.source_dataset, row.poll_external_id, row.hypothesis)].add(row.candidate_id)
    hypothesis_sizes = {key: len(value) for key, value in hypothesis_sizes.items()}
    return first_rows, second_rows, candidates, candidate_index, candidate_by_id, series, hypothesis_sizes


@transaction.atomic
def train_and_predict():
    torch.manual_seed(42)
    random.seed(42)
    first_rows, second_rows, candidates, candidate_index, candidate_by_id, series, hypothesis_sizes = _build_data()
    cuda_available = torch.cuda.is_available()
    device = torch.device("cuda" if cuda_available else "cpu")
    latest_date = max(row.end_date for row in first_rows)

    first_examples = []
    first_targets = []
    first_example_rows = []
    for row in first_rows:
        state_rows = series[row.candidate_id]
        if not any(item.end_date < row.end_date for item in state_rows):
            continue
        first_examples.append(_first_round_features(row, series, row.end_date, hypothesis_sizes))
        first_targets.append([row.intention / 50.0])
        first_example_rows.append(row)
    if len(first_examples) < 100:
        raise TrainingError(f"Exemples exploitables insuffisants pour le premier tour ({len(first_examples)})")

    x_first_raw = torch.tensor(first_examples, dtype=torch.float32)
    y_first = torch.tensor(first_targets, dtype=torch.float32)
    cat_first = torch.tensor([candidate_index[row.candidate_id] for row in first_example_rows], dtype=torch.long)
    train_idx, val_idx = _split_indices(first_example_rows, 0.85)
    x_first = x_first_raw.to(device)
    y_first_device = y_first.to(device)
    cat_first_device = cat_first.to(device)
    mean, std = _make_scaler(x_first, train_idx)
    x_first_scaled = _standardize(x_first, mean, std)

    first_model = FirstRoundNet(len(candidates), x_first.shape[1]).to(device)
    first_model = _fit_model(first_model, x_first_scaled, cat_first_device, y_first_device, train_idx, device, epochs=220, lr=0.012)
    first_validation = _evaluate_regression(first_model, x_first_scaled, cat_first_device, y_first_device, val_idx)
    residual_indices = val_idx if val_idx else train_idx
    first_residuals = _regression_errors(first_model, x_first_scaled, cat_first_device, y_first_device, residual_indices)

    final_first_model = FirstRoundNet(len(candidates), x_first.shape[1]).to(device)
    final_first_model = _fit_model(
        final_first_model,
        x_first_scaled,
        cat_first_device,
        y_first_device,
        list(range(x_first.shape[0])),
        device,
        epochs=220,
        lr=0.012,
    )

    second_groups = defaultdict(list)
    for row in second_rows:
        second_groups[(row.source_dataset, row.poll_external_id, row.hypothesis, row.end_date)].append(row)

    second_examples = []
    second_targets = []
    second_pairs = []
    second_example_rows = []
    for rows in second_groups.values():
        if len(rows) != 2:
            continue
        ordered = sorted(rows, key=lambda row: row.candidate.normalized_name)
        row_a, row_b = ordered
        total = row_a.intention + row_b.intention
        if total <= 0:
            continue
        as_of = row_a.end_date
        vector, _, _ = _pair_features(row_a.candidate_id, row_b.candidate_id, series, as_of + timedelta(days=1), SECOND_ROUND_DATE)
        second_examples.append(vector)
        second_targets.append([row_a.intention / total])
        second_pairs.append((row_a.candidate_id, row_b.candidate_id))
        second_example_rows.append(row_a)
    if len(second_examples) < 10:
        raise TrainingError(f"Duels de second tour exploitables insuffisants ({len(second_examples)})")

    x_second_raw = torch.tensor(second_examples, dtype=torch.float32)[:, PAIR_MODEL_FEATURES]
    y_second = torch.tensor(second_targets, dtype=torch.float32)
    cat_second = torch.tensor(
        [[candidate_index[a], candidate_index[b]] for a, b in second_pairs],
        dtype=torch.long,
    )
    second_train_idx, second_val_idx = _split_indices(second_example_rows, 0.80)
    x_second = x_second_raw.to(device)
    y_second_device = y_second.to(device)
    cat_second_device = cat_second.to(device)
    second_mean, second_std = _make_scaler(x_second, second_train_idx)
    x_second_scaled = _standardize(x_second, second_mean, second_std)

    second_model = SecondRoundNet(len(candidates), x_second.shape[1]).to(device)
    second_model = _fit_model(second_model, x_second_scaled, cat_second_device, y_second_device, second_train_idx, device, epochs=500, lr=0.02, weight_decay=1.0)
    second_validation = _evaluate_classification(second_model, x_second_scaled, cat_second_device, y_second_device, second_val_idx)
    if second_val_idx:
        train_index = torch.tensor(second_train_idx, dtype=torch.long, device=device)
        validation_index = torch.tensor(second_val_idx, dtype=torch.long, device=device)
        base_probability = y_second_device[train_index].mean().clamp(1e-6, 1 - 1e-6)
        base_predictions = base_probability.expand_as(y_second_device[validation_index])
        second_validation["baseline_log_loss"] = round(
            torch.nn.functional.binary_cross_entropy(base_predictions, y_second_device[validation_index]).item(), 4
        )
        second_validation["train_target_mean"] = round(float(base_probability.item()), 4)

    final_second_model = SecondRoundNet(len(candidates), x_second.shape[1]).to(device)
    final_second_model = _fit_model(
        final_second_model,
        x_second_scaled,
        cat_second_device,
        y_second_device,
        list(range(x_second.shape[0])),
        device,
        epochs=500,
        lr=0.02,
        weight_decay=1.0,
    )

    direct_duel_references = load_direct_duel_references()

    current_candidate_ids = set(CurrentAverage.objects.values_list("candidate_id", flat=True))
    active_candidate_ids = set(current_candidate_ids)
    for candidate_id, rows in series.items():
        recent_count = sum(1 for row in rows if row.end_date >= latest_date - timedelta(days=120))
        if recent_count >= 3:
            active_candidate_ids.add(candidate_id)

    recent_first_rows = [row for row in first_rows if row.end_date >= latest_date - timedelta(days=120)]
    recent_hypothesis_sizes = [
        size
        for key, size in hypothesis_sizes.items()
        if any((row.source_dataset, row.poll_external_id, row.hypothesis) == key for row in recent_first_rows)
    ]
    typical_hypothesis_size = (
        sorted(recent_hypothesis_sizes)[len(recent_hypothesis_sizes) // 2]
        if recent_hypothesis_sizes
        else sorted(hypothesis_sizes.values())[len(hypothesis_sizes) // 2]
    )

    inference_rows = []
    inference_states = {}
    inference_cat = []
    for candidate_id in sorted(active_candidate_ids, key=lambda cid: candidate_by_id[cid].name):
        if candidate_id not in series or candidate_id not in candidate_index:
            continue
        vector, state = _first_round_inference_features(candidate_id, series, latest_date, typical_hypothesis_size)
        inference_rows.append(vector)
        inference_states[candidate_id] = state
        inference_cat.append(candidate_index[candidate_id])
    if len(inference_rows) < 2:
        raise TrainingError("Moins de deux candidats actifs peuvent être projetés")

    x_infer = torch.tensor(inference_rows, dtype=torch.float32, device=device)
    x_infer = _standardize(x_infer, mean, std)
    cat_infer = torch.tensor(inference_cat, dtype=torch.long, device=device)
    final_first_model.eval()
    with torch.no_grad():
        raw_scores = (final_first_model(x_infer, cat_infer).squeeze(1) * 50.0).clamp(0.0, 60.0).cpu().tolist()

    inverse_candidate_index = {index: candidate_id for candidate_id, index in candidate_index.items()}
    scored = []
    total_raw = sum(raw_scores) or 1.0
    for position, raw_score in enumerate(raw_scores):
        candidate_id = inverse_candidate_index[inference_cat[position]]
        scored.append(
            {
                "candidate_id": candidate_id,
                "raw": max(float(raw_score), 0.0),
                "normalized": max(float(raw_score), 0.0) * 100.0 / total_raw,
            }
        )
    scored.sort(key=lambda item: item["raw"], reverse=True)
    predicted_score_overrides = {item["candidate_id"]: item["raw"] for item in scored}
    finalists = scored[:2]
    finalist_a_id = finalists[0]["candidate_id"]
    finalist_b_id = finalists[1]["candidate_id"]

    ordered_finalists = sorted([finalist_a_id, finalist_b_id], key=lambda cid: candidate_by_id[cid].normalized_name)
    pair_vector, pair_state_a, pair_state_b = _pair_features(
        ordered_finalists[0], ordered_finalists[1], series, latest_date + timedelta(days=1), SECOND_ROUND_DATE,
        score_overrides=predicted_score_overrides,
    )
    x_pair = torch.tensor([pair_vector], dtype=torch.float32, device=device)[:, PAIR_MODEL_FEATURES]
    x_pair = _standardize(x_pair, second_mean, second_std)
    cat_pair = torch.tensor([[candidate_index[ordered_finalists[0]], candidate_index[ordered_finalists[1]]]], dtype=torch.long, device=device)
    final_second_model.eval()
    with torch.no_grad():
        model_probability_first_ordered = final_second_model(x_pair, cat_pair).item()
    probability_first_ordered, direct_probability_first_ordered, direct_weight_first_ordered, _ = blend_with_direct_duel(
        direct_duel_references, ordered_finalists[0], ordered_finalists[1], model_probability_first_ordered
    )
    if probability_first_ordered >= 0.5:
        winner_id = ordered_finalists[0]
        winner_probability = probability_first_ordered
    else:
        winner_id = ordered_finalists[1]
        winner_probability = 1.0 - probability_first_ordered

    pairwise_strengths = {}
    top_for_matrix = [item["candidate_id"] for item in scored[:8]]
    final_second_model.eval()
    matrix = {}
    with torch.no_grad():
        for candidate_id in top_for_matrix:
            wins = []
            matrix[candidate_id] = {}
            for opponent_id in top_for_matrix:
                if opponent_id == candidate_id:
                    continue
                ordered = sorted([candidate_id, opponent_id], key=lambda cid: candidate_by_id[cid].normalized_name)
                vector, _, _ = _pair_features(ordered[0], ordered[1], series, latest_date + timedelta(days=1), SECOND_ROUND_DATE, score_overrides=predicted_score_overrides)
                x_duel = torch.tensor([vector], dtype=torch.float32, device=device)[:, PAIR_MODEL_FEATURES]
                x_duel = _standardize(x_duel, second_mean, second_std)
                cat_duel = torch.tensor([[candidate_index[ordered[0]], candidate_index[ordered[1]]]], dtype=torch.long, device=device)
                probability_ordered = final_second_model(x_duel, cat_duel).item()
                model_probability_candidate = probability_ordered if ordered[0] == candidate_id else 1.0 - probability_ordered
                probability_candidate, _, _, _ = blend_with_direct_duel(
                    direct_duel_references, candidate_id, opponent_id, model_probability_candidate
                )
                matrix[candidate_id][opponent_id] = probability_candidate
                wins.append(probability_candidate)
            pairwise_strengths[candidate_id] = sum(wins) / len(wins) if wins else 0.5

    mc_items = scored[:10]
    mc_candidate_ids = [item["candidate_id"] for item in mc_items]
    mc_count = len(mc_candidate_ids)
    monte_carlo = {"simulations": 0, "qualification_frequencies": {}, "win_frequencies": {}}
    qualification_by_candidate = {}
    win_by_candidate = {}
    simulated_winner_id = winner_id
    simulated_winner_probability = winner_probability
    simulated_finalist_ids = [finalist_a_id, finalist_b_id]

    if mc_count >= 2 and first_residuals:
        simulations = 4000
        base_scores = torch.tensor([item["raw"] for item in mc_items], dtype=torch.float32, device=device)
        residual_tensor = torch.tensor(first_residuals, dtype=torch.float32, device=device)
        residual_tensor = residual_tensor - residual_tensor.mean()
        final_second_model.eval()
        with torch.no_grad():
            noise_indices = torch.randint(0, residual_tensor.shape[0], (simulations, mc_count), device=device)
            simulated_scores = (base_scores.unsqueeze(0) + residual_tensor[noise_indices]).clamp(0.0, 60.0)
            top_two_positions = torch.topk(simulated_scores, k=2, dim=1).indices
            qualification_counts = torch.bincount(top_two_positions.reshape(-1), minlength=mc_count).float() / simulations

            first_positions = top_two_positions[:, 0]
            second_positions = top_two_positions[:, 1]
            first_scores = simulated_scores.gather(1, first_positions.unsqueeze(1)).squeeze(1)
            second_scores = simulated_scores.gather(1, second_positions.unsqueeze(1)).squeeze(1)
            positions_cpu = top_two_positions.cpu().tolist()
            ordered_category_rows = []
            first_is_ordered_values = []
            sign_values = []
            direct_probability_values = []
            direct_weight_values = []
            for first_position, second_position in positions_cpu:
                first_id = mc_candidate_ids[first_position]
                second_id = mc_candidate_ids[second_position]
                ordered = sorted([first_id, second_id], key=lambda cid: candidate_by_id[cid].normalized_name)
                ordered_category_rows.append([candidate_index[ordered[0]], candidate_index[ordered[1]]])
                first_is_ordered = ordered[0] == first_id
                first_is_ordered_values.append(first_is_ordered)
                sign_values.append(1.0 if first_is_ordered else -1.0)
                direct_probability, direct_weight, _ = direct_duel_probability(direct_duel_references, first_id, second_id)
                direct_probability_values.append(direct_probability if direct_probability is not None else 0.5)
                direct_weight_values.append(direct_weight)

            signs = torch.tensor(sign_values, dtype=torch.float32, device=device)
            round_time_feature = _clip((SECOND_ROUND_DATE - (latest_date + timedelta(days=1))).days / 500.0, -1.0, 2.0)
            dynamic_features = torch.empty((simulations, 2), dtype=torch.float32, device=device)
            dynamic_features[:, 0] = (signs * (first_scores - second_scores) / 20.0).clamp(-2.0, 2.0)
            dynamic_features[:, 1] = round_time_feature
            dynamic_features = _standardize(dynamic_features, second_mean, second_std)
            dynamic_categories = torch.tensor(ordered_category_rows, dtype=torch.long, device=device)
            probability_ordered = final_second_model(dynamic_features, dynamic_categories).squeeze(1)
            first_is_ordered = torch.tensor(first_is_ordered_values, dtype=torch.bool, device=device)
            probability_first_wins = torch.where(first_is_ordered, probability_ordered, 1.0 - probability_ordered)
            direct_probabilities = torch.tensor(direct_probability_values, dtype=torch.float32, device=device)
            direct_weights = torch.tensor(direct_weight_values, dtype=torch.float32, device=device)
            probability_first_wins = (1.0 - direct_weights) * probability_first_wins + direct_weights * direct_probabilities
            random_draws = torch.rand(simulations, device=device)
            winner_positions = torch.where(random_draws < probability_first_wins, first_positions, second_positions)
            win_counts = torch.bincount(winner_positions, minlength=mc_count).float() / simulations

            qualification_by_candidate = {
                mc_candidate_ids[position]: float(qualification_counts[position].item() * 100.0)
                for position in range(mc_count)
            }
            win_by_candidate = {
                mc_candidate_ids[position]: float(win_counts[position].item() * 100.0)
                for position in range(mc_count)
            }
            finalist_positions = torch.argsort(qualification_counts, descending=True)[:2].cpu().tolist()
            simulated_finalist_ids = [mc_candidate_ids[position] for position in finalist_positions]
            winner_position = int(torch.argmax(win_counts).item())
            simulated_winner_id = mc_candidate_ids[winner_position]
            simulated_winner_probability = float(win_counts[winner_position].item())
            monte_carlo = {
                "simulations": simulations,
                "noise_model": "rééchantillonnage des erreurs résiduelles de validation du modèle de premier tour, puis réévaluation des duels à partir des scores simulés et calibration par les duels récents de l’API",
                "residual_count": len(first_residuals),
                "residual_std_pp": round(float(torch.tensor(first_residuals).std(unbiased=False).item()), 3),
                "qualification_frequencies": {
                    candidate_by_id[cid].name: round(value, 2) for cid, value in qualification_by_candidate.items()
                },
                "win_frequencies": {
                    candidate_by_id[cid].name: round(value, 2) for cid, value in win_by_candidate.items()
                },
            }

    run = PredictionRun.objects.create(
        status="success",
        device=str(device),
        cuda_available=cuda_available,
        torch_version=torch.__version__,
        finalist_a_id=simulated_finalist_ids[0],
        finalist_b_id=simulated_finalist_ids[1],
        winner_id=simulated_winner_id,
        winner_probability=simulated_winner_probability * 100.0,
        training_metrics={
            "first_round": {
                "examples": len(first_examples),
                "validation_examples": len(val_idx),
                "validation": first_validation,
                "validation_split": "validation chronologique : les sondages les plus récents sont réservés à l’évaluation",
                "target": "intentions de vote de premier tour observées dans les sondages",
            },
            "second_round": {
                "examples": len(second_examples),
                "validation_examples": len(second_val_idx),
                "validation": second_validation,
                "validation_split": "validation chronologique : les duels les plus récents sont réservés à l’évaluation",
                "target": "rapport des intentions de vote observé dans les duels de second tour",
            },
            "monte_carlo": monte_carlo,
            "latest_poll_date": latest_date.isoformat(),
            "latest_second_round_poll_date": max(row.end_date for row in second_rows).isoformat(),
            "active_candidates": len(scored),
            "direct_duel_reference": {
                "pairs": len(direct_duel_references),
                "weighting": "poids min(nombre de duels récents / 8, 1) dans la calibration des rapports de force",
            },
            "pair_probability_model_ordered_first": round(model_probability_first_ordered * 100.0, 2),
            "pair_probability_direct_ordered_first": round(direct_probability_first_ordered * 100.0, 2) if direct_probability_first_ordered is not None else None,
            "pair_probability_direct_weight": round(direct_weight_first_ordered, 3),
            "pair_probability_ordered_first": round(probability_first_ordered * 100.0, 2),
        },
        notes=(
            "Projection neuronale entraînée exclusivement sur les sondages importés. "
            "Les cibles d'entraînement sont des intentions de vote publiées, pas le résultat futur réel. "
            "Le résultat est donc une projection probabiliste et non une certitude électorale."
        ),
    )

    CandidatePrediction.objects.bulk_create(
        [
            CandidatePrediction(
                run=run,
                candidate_id=item["candidate_id"],
                first_round_raw=item["raw"],
                first_round_normalized=item["normalized"],
                first_round_rank=rank,
                qualification_probability=qualification_by_candidate.get(item["candidate_id"], 0.0),
                pairwise_strength=pairwise_strengths.get(item["candidate_id"], 0.0) * 100.0,
                is_finalist=item["candidate_id"] in set(simulated_finalist_ids),
                is_winner=item["candidate_id"] == simulated_winner_id,
                details={
                    "state": inference_states.get(item["candidate_id"], {}),
                    "win_frequency": round(win_by_candidate.get(item["candidate_id"], 0.0), 2),
                    "pairwise_matrix": {
                        candidate_by_id[opponent_id].name: round(probability * 100.0, 2)
                        for opponent_id, probability in matrix.get(item["candidate_id"], {}).items()
                    },
                },
            )
            for rank, item in enumerate(scored, start=1)
        ],
        batch_size=200,
    )

    ARTIFACT_PATH.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "first_model_state": final_first_model.state_dict(),
            "second_model_state": final_second_model.state_dict(),
            "first_scaler_mean": mean.cpu(),
            "first_scaler_std": std.cpu(),
            "second_scaler_mean": second_mean.cpu(),
            "second_scaler_std": second_std.cpu(),
            "candidate_index": candidate_index,
            "candidate_names": {candidate.id: candidate.name for candidate in candidates},
            "latest_poll_date": latest_date.isoformat(),
            "feature_version": 2,
        },
        ARTIFACT_PATH,
    )
    return run
