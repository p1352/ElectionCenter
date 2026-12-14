(() => {
    const palette = [
        "#5eead4", "#60a5fa", "#f472b6", "#fbbf24", "#a78bfa", "#34d399",
        "#fb7185", "#93c5fd", "#f97316", "#c084fc", "#22d3ee", "#facc15"
    ];

    const state = {
        data: null,
        activeTab: "overview",
    };

    const $ = (selector) => document.querySelector(selector);
    const cssColor = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>'"]/g, (char) => ({
            "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;"
        }[char]));
    }

    function colorFor(label) {
        let hash = 0;
        for (let index = 0; index < label.length; index += 1) {
            hash = (hash * 31 + label.charCodeAt(index)) >>> 0;
        }
        return palette[hash % palette.length];
    }

    function formatNumber(value, digits = 1) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
        return new Intl.NumberFormat("fr-FR", { maximumFractionDigits: digits, minimumFractionDigits: digits }).format(Number(value));
    }

    function formatDate(value) {
        if (!value) return "—";
        const date = new Date(value.length === 10 ? `${value}T12:00:00` : value);
        if (Number.isNaN(date.getTime())) return value;
        return new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "long", year: "numeric" }).format(date);
    }

    function prepareCanvas(canvas) {
        const ratio = window.devicePixelRatio || 1;
        const cssWidth = Math.max(canvas.clientWidth || canvas.parentElement.clientWidth || 640, 320);
        const cssHeight = Number(canvas.getAttribute("height")) || 340;
        canvas.width = Math.floor(cssWidth * ratio);
        canvas.height = Math.floor(cssHeight * ratio);
        canvas.style.height = `${cssHeight}px`;
        const ctx = canvas.getContext("2d");
        ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        ctx.clearRect(0, 0, cssWidth, cssHeight);
        return { ctx, width: cssWidth, height: cssHeight };
    }

    function drawEmpty(canvas, message = "Aucune donnée importée") {
        const { ctx, width, height } = prepareCanvas(canvas);
        ctx.fillStyle = cssColor("--muted") || "#98a8bd";
        ctx.font = "14px system-ui";
        ctx.textAlign = "center";
        ctx.fillText(message, width / 2, height / 2);
    }

    function drawHorizontalBars(canvas, rows, options = {}) {
        const data = (rows || []).filter((row) => Number.isFinite(Number(row.value))).slice(0, options.limit || 14);
        if (!data.length) {
            drawEmpty(canvas);
            return;
        }
        const { ctx, width, height } = prepareCanvas(canvas);
        const left = options.compact ? 148 : 168;
        const right = 62;
        const top = 18;
        const bottom = 24;
        const chartWidth = width - left - right;
        const rowHeight = (height - top - bottom) / data.length;
        const maxValue = Math.max(...data.map((row) => Number(row.value)), 1) * 1.08;
        const muted = cssColor("--muted") || "#98a8bd";
        const border = "rgba(148, 163, 184, 0.15)";

        ctx.font = "12px system-ui";
        data.forEach((row, index) => {
            const y = top + index * rowHeight;
            const barHeight = Math.max(12, rowHeight * 0.56);
            const value = Number(row.value);
            const barWidth = Math.max(2, (value / maxValue) * chartWidth);
            const color = row.color || colorFor(row.label);

            ctx.fillStyle = row.highlight ? "#ffffff" : muted;
            ctx.textAlign = "right";
            ctx.textBaseline = "middle";
            const label = row.label.length > 24 ? `${row.label.slice(0, 23)}…` : row.label;
            ctx.fillText(label, left - 12, y + rowHeight / 2);

            ctx.fillStyle = "rgba(148, 163, 184, 0.09)";
            roundRect(ctx, left, y + (rowHeight - barHeight) / 2, chartWidth, barHeight, 8);
            ctx.fill();

            const gradient = ctx.createLinearGradient(left, 0, left + barWidth, 0);
            gradient.addColorStop(0, color);
            gradient.addColorStop(1, `${color}bb`);
            ctx.fillStyle = gradient;
            roundRect(ctx, left, y + (rowHeight - barHeight) / 2, barWidth, barHeight, 8);
            ctx.fill();

            ctx.strokeStyle = border;
            ctx.beginPath();
            ctx.moveTo(left, y + rowHeight);
            ctx.lineTo(left + chartWidth, y + rowHeight);
            ctx.stroke();

            ctx.fillStyle = "#ffffff";
            ctx.textAlign = "left";
            ctx.font = "bold 12px system-ui";
            ctx.fillText(`${formatNumber(value, 1)} ${options.unit || "%"}`, left + barWidth + 8, y + rowHeight / 2);
            ctx.font = "12px system-ui";
        });
    }

    function roundRect(ctx, x, y, width, height, radius) {
        const r = Math.min(radius, width / 2, height / 2);
        ctx.beginPath();
        ctx.moveTo(x + r, y);
        ctx.arcTo(x + width, y, x + width, y + height, r);
        ctx.arcTo(x + width, y + height, x, y + height, r);
        ctx.arcTo(x, y + height, x, y, r);
        ctx.arcTo(x, y, x + width, y, r);
        ctx.closePath();
    }

    function drawLineChart(canvas, groupedSeries, options = {}) {
        const entries = Object.entries(groupedSeries || {}).filter(([, points]) => points && points.length).slice(0, options.limit || 8);
        if (!entries.length) {
            drawEmpty(canvas);
            return;
        }
        const labels = [...new Set(entries.flatMap(([, points]) => points.map((point) => point.period || point.month)))].sort();
        if (!labels.length) {
            drawEmpty(canvas);
            return;
        }
        const { ctx, width, height } = prepareCanvas(canvas);
        const left = 48;
        const right = 18;
        const top = 22;
        const legendHeight = entries.length > 5 ? 86 : 48;
        const bottom = 38 + legendHeight;
        const chartWidth = width - left - right;
        const chartHeight = height - top - bottom;
        const allValues = entries.flatMap(([, points]) => points.map((point) => Number(point.value ?? point.average))).filter(Number.isFinite);
        const maxValue = Math.max(...allValues, 5) * 1.12;
        const minValue = Math.min(0, ...allValues);
        const muted = cssColor("--muted") || "#98a8bd";

        ctx.strokeStyle = "rgba(148, 163, 184, 0.13)";
        ctx.fillStyle = muted;
        ctx.font = "11px system-ui";
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        for (let step = 0; step <= 4; step += 1) {
            const value = minValue + ((maxValue - minValue) * step) / 4;
            const y = top + chartHeight - ((value - minValue) / (maxValue - minValue)) * chartHeight;
            ctx.beginPath();
            ctx.moveTo(left, y);
            ctx.lineTo(width - right, y);
            ctx.stroke();
            ctx.fillText(formatNumber(value, 0), left - 8, y);
        }

        const xFor = (label) => {
            if (labels.length === 1) return left + chartWidth / 2;
            return left + (labels.indexOf(label) / (labels.length - 1)) * chartWidth;
        };
        const yFor = (value) => top + chartHeight - ((value - minValue) / (maxValue - minValue)) * chartHeight;

        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        const labelEvery = Math.max(1, Math.ceil(labels.length / 6));
        labels.forEach((label, index) => {
            if (index % labelEvery !== 0 && index !== labels.length - 1) return;
            ctx.fillStyle = muted;
            ctx.fillText(shortPeriod(label), xFor(label), top + chartHeight + 8);
        });

        entries.forEach(([name, points]) => {
            const color = colorFor(name);
            const pointMap = new Map(points.map((point) => [point.period || point.month, Number(point.value ?? point.average)]));
            ctx.strokeStyle = color;
            ctx.lineWidth = 2.5;
            ctx.lineJoin = "round";
            ctx.lineCap = "round";
            ctx.beginPath();
            let drawing = false;
            labels.forEach((label) => {
                const value = pointMap.get(label);
                if (!Number.isFinite(value)) {
                    drawing = false;
                    return;
                }
                const x = xFor(label);
                const y = yFor(value);
                if (!drawing) {
                    ctx.moveTo(x, y);
                    drawing = true;
                } else {
                    ctx.lineTo(x, y);
                }
            });
            ctx.stroke();

            labels.forEach((label) => {
                const value = pointMap.get(label);
                if (!Number.isFinite(value)) return;
                ctx.fillStyle = color;
                ctx.beginPath();
                ctx.arc(xFor(label), yFor(value), 3, 0, Math.PI * 2);
                ctx.fill();
            });
        });

        let legendX = left;
        let legendY = height - legendHeight + 14;
        ctx.font = "12px system-ui";
        entries.forEach(([name]) => {
            const color = colorFor(name);
            const label = name.length > 18 ? `${name.slice(0, 17)}…` : name;
            const textWidth = ctx.measureText(label).width;
            if (legendX + textWidth + 30 > width - right) {
                legendX = left;
                legendY += 18;
            }
            ctx.fillStyle = color;
            ctx.beginPath();
            ctx.arc(legendX + 5, legendY + 4, 4, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = "#d7e4f4";
            ctx.textAlign = "left";
            ctx.textBaseline = "middle";
            ctx.fillText(label, legendX + 14, legendY + 4);
            legendX += textWidth + 30;
        });
    }

    function shortPeriod(label) {
        if (/^\d{4}-\d{2}$/.test(label)) {
            const [year, month] = label.split("-");
            return `${month}/${year.slice(2)}`;
        }
        if (/^\d{4}-\d{2}-\d{2}$/.test(label)) {
            const [, month, day] = label.split("-");
            return `${day}/${month}`;
        }
        return label;
    }

    function drawDuelChart(canvas, duels) {
        if (!duels || !duels.length) {
            drawEmpty(canvas);
            return;
        }
        const { ctx, width, height } = prepareCanvas(canvas);
        const left = 180;
        const right = 26;
        const top = 24;
        const bottom = 34;
        const chartWidth = width - left - right;
        const rowHeight = (height - top - bottom) / duels.length;
        const muted = cssColor("--muted") || "#98a8bd";

        duels.forEach((duel, index) => {
            const y = top + index * rowHeight + rowHeight / 2;
            const center = left + chartWidth / 2;
            const halfWidth = chartWidth / 2;
            const widthA = halfWidth * Math.min(Number(duel.score_a), 100) / 100;
            const widthB = halfWidth * Math.min(Number(duel.score_b), 100) / 100;
            const colorA = colorFor(duel.candidate_a);
            const colorB = colorFor(duel.candidate_b);

            ctx.fillStyle = muted;
            ctx.font = "12px system-ui";
            ctx.textAlign = "right";
            ctx.textBaseline = "middle";
            const title = `${duel.candidate_a} / ${duel.candidate_b}`;
            ctx.fillText(title.length > 28 ? `${title.slice(0, 27)}…` : title, left - 12, y);

            ctx.fillStyle = "rgba(148, 163, 184, 0.10)";
            roundRect(ctx, left, y - 7, halfWidth - 4, 14, 7);
            ctx.fill();
            roundRect(ctx, center + 4, y - 7, halfWidth - 4, 14, 7);
            ctx.fill();

            ctx.fillStyle = colorA;
            roundRect(ctx, center - 4 - widthA, y - 7, widthA, 14, 7);
            ctx.fill();
            ctx.fillStyle = colorB;
            roundRect(ctx, center + 4, y - 7, widthB, 14, 7);
            ctx.fill();

            ctx.strokeStyle = "rgba(237, 244, 255, 0.32)";
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(center, y - 11);
            ctx.lineTo(center, y + 11);
            ctx.stroke();

            ctx.fillStyle = "#ffffff";
            ctx.font = "bold 11px system-ui";
            ctx.textAlign = "right";
            ctx.fillText(formatNumber(duel.score_a, 1), center - 10 - widthA, y);
            ctx.textAlign = "left";
            ctx.fillText(formatNumber(duel.score_b, 1), center + 10 + widthB, y);
        });

        ctx.fillStyle = muted;
        ctx.font = "11px system-ui";
        ctx.textAlign = "center";
        ctx.fillText("0 %", left, height - 14);
        ctx.fillText("50 %", left + chartWidth / 2, height - 14);
        ctx.fillText("100 %", left + chartWidth, height - 14);
    }

    function renderTable(element, headers, rows) {
        const headerHtml = headers.map((header) => `<th>${escapeHtml(header)}</th>`).join("");
        const bodyHtml = rows.length
            ? rows.map((row) => `<tr class="${row.highlight ? "highlight" : ""}">${row.cells.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("")
            : `<tr><td colspan="${headers.length}" class="muted">Aucune donnée disponible</td></tr>`;
        element.innerHTML = `<thead><tr>${headerHtml}</tr></thead><tbody>${bodyHtml}</tbody>`;
    }

    function renderHero(data) {
        const prediction = data.prediction;
        $("#firstRoundDate").textContent = formatDate(data.election.first_round);
        $("#secondRoundDate").textContent = formatDate(data.election.second_round);

        if (!prediction) {
            $("#winnerName").textContent = "Aucune projection";
            $("#winnerProbability").textContent = "Cliquez sur « Mettre à jour » pour importer et entraîner le modèle.";
            $("#finalistA").textContent = "—";
            $("#finalistB").textContent = "—";
            $("#firstRoundScores").textContent = "—";
            $("#torchDevice").textContent = "—";
            $("#torchVersion").textContent = "—";
            $("#trainingDate").textContent = "—";
            return;
        }

        $("#winnerName").textContent = prediction.winner ? prediction.winner.name : "—";
        $("#winnerProbability").textContent = `Fréquence de victoire sur ${prediction.training_metrics?.monte_carlo?.simulations || 0} simulations : ${formatNumber(prediction.winner_probability, 1)} %`;
        const finalists = prediction.finalists.filter(Boolean);
        $("#finalistA").textContent = finalists[0] ? finalists[0].name : "—";
        $("#finalistB").textContent = finalists[1] ? finalists[1].name : "—";
        const finalistRows = prediction.candidates.filter((item) => item.is_finalist);
        $("#firstRoundScores").textContent = finalistRows.length
            ? finalistRows.map((item) => `${item.candidate} : ${formatNumber(item.first_round_raw, 1)} pts`).join(" · ")
            : "—";
        $("#torchDevice").textContent = prediction.cuda_available ? `CUDA — ${prediction.device}` : `CPU — ${prediction.device}`;
        $("#torchVersion").textContent = `PyTorch ${prediction.torch_version}`;
        $("#trainingDate").textContent = `Entraîné le ${formatDate(prediction.created_at)}`;
    }

    function renderOverview(data) {
        const combined = data.methodologies.combined_weighted;
        const rows = combined.rows || [];
        drawHorizontalBars($("#combinedChart"), rows.map((row) => ({
            label: row.candidate,
            value: row.value,
            highlight: row.details?.trend_30d > 0,
        })));
        renderTable($("#combinedTable"), ["Rang", "Candidat·e", "Score", "Tendance 30 j", "Obs."], rows.map((row, index) => {
            const trend = Number(row.details?.trend_30d || 0);
            return {
                highlight: index < 2,
                cells: [
                    `<span class="rank-badge">${index + 1}</span>`,
                    escapeHtml(row.candidate),
                    `<span class="value-strong">${formatNumber(row.value, 1)} %</span>`,
                    `<span class="${trend >= 0 ? "delta-positive" : "delta-negative"}">${trend >= 0 ? "+" : ""}${formatNumber(trend, 1)} pt</span>`,
                    escapeHtml(row.details?.observations ?? "—"),
                ],
            };
        }));
        const detail = rows[0]?.details;
        $("#combinedWindow").textContent = detail
            ? `Fenêtre de calcul : ${formatDate(detail.oldest_date)} → ${formatDate(detail.newest_date)} · référence ${formatDate(detail.reference_date)}`
            : "En attente d'import";
    }

    function renderMethods(data) {
        const container = $("#methodCards");
        container.innerHTML = "";
        Object.entries(data.methodologies).forEach(([key, method], methodIndex) => {
            const card = document.createElement("article");
            card.className = "card method-card";
            const canvasId = `method-chart-${key}`;
            card.innerHTML = `
                <span class="eyebrow">${escapeHtml(method.label)}</span>
                <p class="description">${escapeHtml(method.description)}</p>
                <canvas id="${canvasId}" height="245"></canvas>
                <div class="table-wrap"><table></table></div>
            `;
            container.appendChild(card);
            drawHorizontalBars(card.querySelector("canvas"), (method.rows || []).slice(0, 8).map((row) => ({ label: row.candidate, value: row.value })), { compact: true, limit: 8 });
            renderTable(card.querySelector("table"), ["#", "Candidat·e", "Score"], (method.rows || []).slice(0, 6).map((row, index) => ({
                highlight: index === 0,
                cells: [String(index + 1), escapeHtml(row.candidate), `<strong>${formatNumber(row.value, 1)} %</strong>`],
            })));
            if (methodIndex === 0) card.scrollTop = 0;
        });
    }

    function renderEvolution(data) {
        drawLineChart($("#monthlyChart"), data.series.monthly_mean);
        drawLineChart($("#monthlySampleChart"), data.series.monthly_sample_weighted);
        drawLineChart($("#rollingChart"), data.series.rolling_time_weighted);
        const currentTop = (data.reference.current || []).slice(0, 8).map((row) => row.candidate);
        const apiMonthly = {};
        currentTop.forEach((name) => {
            if (data.reference.monthly[name]) {
                apiMonthly[name] = data.reference.monthly[name].map((point) => ({
                    period: point.month,
                    value: point.average,
                    observations: point.hypotheses,
                }));
            }
        });
        drawLineChart($("#apiMonthlyChart"), apiMonthly);
    }

    function renderModel(data) {
        const prediction = data.prediction;
        if (!prediction) {
            drawEmpty($("#predictionChart"), "Entraînement non encore lancé");
            renderTable($("#predictionTable"), ["Rang", "Candidat·e", "Projection"], []);
            $("#metricsList").innerHTML = "<p class='muted'>Aucun modèle entraîné.</p>";
            $("#pairwiseMatrix").innerHTML = "<p class='muted'>Aucune matrice disponible.</p>";
            $("#modelSummary").textContent = "En attente d'import.";
            return;
        }
        const candidates = prediction.candidates || [];
        drawHorizontalBars($("#predictionChart"), candidates.slice(0, 12).map((row) => ({
            label: row.candidate,
            value: row.first_round_raw,
            color: row.is_finalist ? colorFor(row.candidate) : undefined,
            highlight: row.is_finalist,
        })), { limit: 12, unit: "pts" });

        renderTable($("#predictionTable"), ["Rang", "Candidat·e", "Score brut", "Part normalisée", "Qualification", "Victoire"], candidates.map((row) => ({
            highlight: row.is_finalist,
            cells: [
                `<span class="rank-badge">${row.first_round_rank}</span>`,
                escapeHtml(row.candidate),
                `${formatNumber(row.first_round_raw, 1)} pts`,
                `<strong>${formatNumber(row.first_round_normalized, 1)} %</strong>`,
                `${formatNumber(row.qualification_probability, 1)} %`,
                `<strong>${formatNumber(row.details?.win_frequency ?? 0, 1)} %</strong>`,
            ],
        })));

        const first = prediction.training_metrics?.first_round || {};
        const second = prediction.training_metrics?.second_round || {};
        const metrics = [
            ["Exemples premier tour", first.examples ?? "—"],
            ["Exemples validation T1", first.validation_examples ?? "—"],
            ["Validation T1", "chronologique"],
            ["Erreur absolue validation T1", first.validation?.mae_pp != null ? `${formatNumber(first.validation.mae_pp, 2)} pts` : "—"],
            ["RMSE validation T1", first.validation?.rmse_pp != null ? `${formatNumber(first.validation.rmse_pp, 2)} pts` : "—"],
            ["Duels second tour", second.examples ?? "—"],
            ["Exemples validation T2", second.validation_examples ?? "—"],
            ["Validation T2", "chronologique"],
            ["Log-loss validation T2", second.validation?.log_loss ?? "—"],
            ["Log-loss baseline T2", second.validation?.baseline_log_loss ?? "—"],
            ["Exactitude validation T2", second.validation?.accuracy != null ? `${formatNumber(second.validation.accuracy * 100, 1)} %` : "—"],
            ["Dernier sondage T1", formatDate(prediction.training_metrics?.latest_poll_date)],
            ["Dernier duel T2", formatDate(prediction.training_metrics?.latest_second_round_poll_date)],
            ["Candidats projetés", prediction.training_metrics?.active_candidates ?? "—"],
            ["Duels API utilisés en calibration", prediction.training_metrics?.direct_duel_reference?.pairs ?? "—"],
            ["Simulations Monte Carlo", prediction.training_metrics?.monte_carlo?.simulations ?? "—"],
            ["Bruit résiduel validation", prediction.training_metrics?.monte_carlo?.residual_std_pp != null ? `± ${formatNumber(prediction.training_metrics.monte_carlo.residual_std_pp, 2)} pts` : "—"],
        ];
        $("#metricsList").innerHTML = metrics.map(([label, value]) => `
            <div class="metric-item"><span>${escapeHtml(label)}</span><span>${escapeHtml(value)}</span></div>
        `).join("");

        const latest = prediction.training_metrics?.latest_poll_date;
        $("#modelSummary").textContent = `Modèle entraîné sur ${first.examples || 0} observations de premier tour et ${second.examples || 0} duels de second tour réels. Dernier terrain intégré : ${formatDate(latest)}.`;

        renderPairwiseMatrix(candidates.slice(0, 6));
    }

    function renderPairwiseMatrix(topCandidates) {
        const container = $("#pairwiseMatrix");
        const rows = [];
        const seen = new Set();
        topCandidates.forEach((candidate) => {
            const matrix = candidate.details?.pairwise_matrix || {};
            Object.entries(matrix).forEach(([opponent, probability]) => {
                const key = [candidate.candidate, opponent].sort().join("||");
                if (seen.has(key)) return;
                seen.add(key);
                const probabilityCandidate = Number(probability);
                rows.push({
                    a: candidate.candidate,
                    b: opponent,
                    pa: probabilityCandidate,
                    pb: 100 - probabilityCandidate,
                });
            });
        });
        rows.sort((a, b) => Math.abs(b.pa - b.pb) - Math.abs(a.pa - a.pb));
        container.innerHTML = rows.length ? rows.slice(0, 12).map((row) => `
            <div class="duel-row">
                <div><strong>${escapeHtml(row.a)}</strong><br><span class="duel-score">${formatNumber(row.pa, 1)} %</span></div>
                <div class="muted">contre</div>
                <div class="right"><strong>${escapeHtml(row.b)}</strong><br><span class="duel-score">${formatNumber(row.pb, 1)} %</span></div>
            </div>
        `).join("") : "<p class='muted'>Matrice indisponible.</p>";
    }

    function renderDuels(data) {
        const duels = data.reference.duels || [];
        drawDuelChart($("#duelsChart"), duels);
        renderTable($("#duelsTable"), ["Duel", "Score", "Sondages", "Dernier"], duels.map((duel) => ({
            highlight: false,
            cells: [
                `${escapeHtml(duel.candidate_a)} / ${escapeHtml(duel.candidate_b)}`,
                `<strong>${formatNumber(duel.score_a, 1)} / ${formatNumber(duel.score_b, 1)}</strong>`,
                escapeHtml(duel.polls_count),
                escapeHtml(formatDate(duel.last_poll_date)),
            ],
        })));
    }

    function renderSources(data) {
        const stats = [
            [data.counts.observations || 0, "Lignes de sondages importées"],
            [data.counts.first_round_observations || 0, "Observations de premier tour"],
            [data.counts.second_round_observations || 0, "Observations de second tour"],
            [data.counts.candidates_with_metrics || 0, "Candidats avec métriques"],
        ];
        $("#sourceStats").innerHTML = stats.map(([value, label]) => `
            <div class="stat-card"><strong>${escapeHtml(value)}</strong><span>${escapeHtml(label)}</span></div>
        `).join("");

        renderTable($("#apiCurrentTable"), ["Rang", "Candidat·e", "Moyenne", "Hypothèses"], (data.reference.current || []).map((row) => ({
            highlight: row.rank <= 2,
            cells: [
                `<span class="rank-badge">${row.rank}</span>`,
                escapeHtml(row.candidate),
                `<strong>${formatNumber(row.average, 1)} %</strong>`,
                escapeHtml(row.hypotheses),
            ],
        })));

        const update = data.last_update;
        const logPayload = update ? {
            statut: update.status,
            message: update.message,
            debut: update.started_at,
            fin: update.finished_at,
            lignes_api_tabulaire: update.tabular_rows,
            lignes_historiques: update.raw_rows,
            observations_consolidees: update.observations_rows,
            ressources: update.resources,
        } : { statut: "aucun import" };
        $("#importLog").textContent = JSON.stringify(logPayload, null, 2);

        if (update) {
            $("#dataStatus").textContent = `${update.status === "success" ? "Données à jour" : "Dernière mise à jour en erreur"} · ${formatDate(update.finished_at || update.started_at)}`;
        } else {
            $("#dataStatus").textContent = "Aucune donnée importée";
        }
    }

    function renderAll() {
        if (!state.data) return;
        renderHero(state.data);
        renderOverview(state.data);
        renderMethods(state.data);
        renderEvolution(state.data);
        renderModel(state.data);
        renderDuels(state.data);
        renderSources(state.data);
    }

    function renderVisibleCharts() {
        requestAnimationFrame(() => {
            if (!state.data) return;
            if (state.activeTab === "overview") renderOverview(state.data);
            if (state.activeTab === "methods") renderMethods(state.data);
            if (state.activeTab === "evolution") renderEvolution(state.data);
            if (state.activeTab === "model") renderModel(state.data);
            if (state.activeTab === "duels") renderDuels(state.data);
        });
    }

    async function fetchDashboard() {
        const response = await fetch("/api/dashboard/", { headers: { "Accept": "application/json" } });
        if (!response.ok) throw new Error(`Erreur HTTP ${response.status}`);
        state.data = await response.json();
        renderAll();
    }

    async function updateData() {
        const button = $("#updateButton");
        const overlay = $("#loadingOverlay");
        const token = document.querySelector("meta[name='csrf-token']")?.getAttribute("content") || "";
        button.disabled = true;
        overlay.classList.remove("hidden");
        $("#dataStatus").textContent = "Import et entraînement en cours…";
        try {
            const response = await fetch("/api/update/", {
                method: "POST",
                headers: {
                    "Accept": "application/json",
                    "X-CSRFToken": token,
                },
            });
            const payload = await response.json();
            state.data = payload;
            renderAll();
            const result = payload.update_result || {};
            $("#dataStatus").textContent = result.status === "success"
                ? "Mise à jour terminée"
                : `Erreur : ${result.message || response.status}`;
            if (!response.ok) {
                console.warn("Mise à jour en erreur", payload);
            }
        } catch (error) {
            console.error(error);
            $("#dataStatus").textContent = `Erreur de mise à jour : ${error.message}`;
        } finally {
            button.disabled = false;
            overlay.classList.add("hidden");
        }
    }

    function setupTabs() {
        document.querySelectorAll(".tab").forEach((button) => {
            button.addEventListener("click", () => {
                document.querySelectorAll(".tab").forEach((item) => item.classList.remove("active"));
                document.querySelectorAll(".tab-panel").forEach((panel) => panel.classList.remove("active"));
                button.classList.add("active");
                state.activeTab = button.dataset.tab;
                $(`#panel-${state.activeTab}`).classList.add("active");
                renderVisibleCharts();
            });
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        setupTabs();
        $("#updateButton").addEventListener("click", updateData);
        fetchDashboard().catch((error) => {
            window.__dashboardError = { message: error.message, stack: error.stack };
            console.error(error);
            $("#dataStatus").textContent = `Erreur de chargement : ${error.message}`;
        });
        window.addEventListener("resize", () => renderVisibleCharts());
    });
})();
