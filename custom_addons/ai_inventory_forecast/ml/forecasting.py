import base64
import io
import math
import time
from datetime import timedelta

import joblib
import numpy as np
from sklearn.cluster import KMeans
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


FEATURE_NAMES = [
    'lag_1',
    'lag_2',
    'lag_4',
    'lag_8',
    'rolling_mean_4',
    'rolling_std_4',
    'rolling_mean_12',
    'week_sin',
    'week_cos',
    'trend_idx',
    'product_mean',
    'product_cv',
]

FEATURE_LABELS = {
    'lag_1': 'Prior Week Momentum',
    'lag_2': '2-Week Lag Demand',
    'lag_4': 'Monthly Cycle (4-Wk Lag)',
    'lag_8': 'Bi-Monthly Lag (8-Wk)',
    'rolling_mean_4': '4-Week Rolling Trend',
    'rolling_std_4': 'Short-Term Volatility',
    'rolling_mean_12': 'Quarterly Baseline',
    'week_sin': 'Annual Seasonality (Sin)',
    'week_cos': 'Annual Seasonality (Cos)',
    'trend_idx': 'Long-Term Growth Trend',
    'product_mean': 'SKU Velocity Scale',
    'product_cv': 'SKU Volatility Profile',
}

SERVICE_LEVEL_Z = {
    '0.90': 1.282,
    '0.95': 1.645,
    '0.98': 2.054,
    '0.99': 2.326,
}


def _safe_smape(y_true, y_pred):
    """Symmetric MAPE (%) robust to zero-demand weeks."""
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    denom = np.abs(y_true) + np.abs(y_pred)
    mask = denom > 1e-6
    if not np.any(mask):
        return 0.0
    return float(np.mean(2.0 * np.abs(y_pred[mask] - y_true[mask]) / denom[mask]) * 100.0)


def _build_estimator(algo_key):
    if algo_key == 'gbr':
        return GradientBoostingRegressor(
            n_estimators=120,
            max_depth=4,
            learning_rate=0.07,
            subsample=0.85,
            random_state=42,
        )
    if algo_key == 'rf':
        return RandomForestRegressor(
            n_estimators=100,
            max_depth=8,
            min_samples_leaf=2,
            random_state=42,
            n_jobs=1,
        )
    if algo_key == 'ridge':
        return Pipeline([
            ('scaler', StandardScaler()),
            ('ridge', Ridge(alpha=1.5, random_state=42)),
        ])
    raise ValueError(f"Unsupported algorithm: {algo_key}")


def _extract_feature_vector(series_vals, idx, week_of_year, total_len, prod_mean, prod_cv):
    """Build a single 12-feature row for time index `idx` using only past values."""
    def _lag(k):
        pos = idx - k
        if pos >= 0:
            return float(series_vals[pos])
        return float(prod_mean)

    lag_1 = _lag(1)
    lag_2 = _lag(2)
    lag_4 = _lag(4)
    lag_8 = _lag(8)

    w4_start = max(0, idx - 4)
    w4 = series_vals[w4_start:idx] if idx > 0 else [prod_mean]
    rolling_mean_4 = float(np.mean(w4))
    rolling_std_4 = float(np.std(w4)) if len(w4) > 1 else 0.0

    w12_start = max(0, idx - 12)
    w12 = series_vals[w12_start:idx] if idx > 0 else [prod_mean]
    rolling_mean_12 = float(np.mean(w12))

    angle = 2.0 * math.pi * (week_of_year / 52.0)
    week_sin = math.sin(angle)
    week_cos = math.cos(angle)
    trend_idx = float(idx) / max(float(total_len), 1.0)

    return [
        lag_1,
        lag_2,
        lag_4,
        lag_8,
        rolling_mean_4,
        rolling_std_4,
        rolling_mean_12,
        week_sin,
        week_cos,
        trend_idx,
        float(prod_mean),
        float(prod_cv),
    ]


def _extract_feature_importances(estimator):
    """Return normalized feature importances (%) keyed by human-readable label."""
    if hasattr(estimator, 'feature_importances_'):
        raw = np.asarray(estimator.feature_importances_, dtype=float)
    elif hasattr(estimator, 'named_steps') and 'ridge' in estimator.named_steps:
        raw = np.abs(np.asarray(estimator.named_steps['ridge'].coef_, dtype=float))
    else:
        raw = np.ones(len(FEATURE_NAMES), dtype=float)

    total = float(np.sum(raw))
    if total <= 1e-9:
        raw = np.ones(len(FEATURE_NAMES), dtype=float)
        total = float(len(FEATURE_NAMES))

    weights = (raw / total) * 100.0
    result = []
    for fname, weight in zip(FEATURE_NAMES, weights):
        result.append({
            'feature': fname,
            'label': FEATURE_LABELS.get(fname, fname),
            'importance': round(float(weight), 2),
        })
    result.sort(key=lambda x: x['importance'], reverse=True)
    return result


def train_demand_model(product_series_map, algorithm='auto'):
    """Train and benchmark ML demand forecasting models on weekly product history.

    Args:
        product_series_map: dict of {
            product_id: {
                'weeks': [date, ...],   # sorted ascending weekly start dates
                'qtys': [float, ...],   # demand per week
            }
        }
        algorithm: 'auto', 'gbr', 'rf', or 'ridge'

    Returns:
        dict with serialized model artifact, metrics, benchmark arena, and feature importances.
    """
    t0 = time.perf_counter()

    X_train_list, y_train_list = [], []
    X_val_list, y_val_list = [], []
    X_full_list, y_full_list = [], []
    val_prod_ids = []

    product_stats = {}
    min_warmup = 4

    for pid, data in product_series_map.items():
        weeks = data['weeks']
        qtys = [max(0.0, float(q)) for q in data['qtys']]
        n = len(qtys)
        if n < 6:
            continue

        arr = np.asarray(qtys, dtype=float)
        p_mean = float(np.mean(arr))
        p_std = float(np.std(arr))
        p_cv = float(p_std / p_mean) if p_mean > 1e-6 else 0.0
        product_stats[pid] = {'mean': p_mean, 'std': p_std, 'cv': p_cv, 'n_weeks': n}

        val_size = min(8, max(2, n // 5))
        split_idx = n - val_size

        for idx in range(min_warmup, n):
            woy = weeks[idx].isocalendar()[1]
            feat = _extract_feature_vector(qtys, idx, woy, n, p_mean, p_cv)
            target = qtys[idx]
            X_full_list.append(feat)
            y_full_list.append(target)
            if idx < split_idx:
                X_train_list.append(feat)
                y_train_list.append(target)
            else:
                X_val_list.append(feat)
                y_val_list.append(target)
                val_prod_ids.append(pid)

    if len(X_full_list) < 10 or len(X_train_list) < 6 or len(X_val_list) < 2:
        raise ValueError(
            "Insufficient historical sales data to train the ML model. "
            "At least 6 weeks of sales history across products is required."
        )

    X_train = np.asarray(X_train_list, dtype=float)
    y_train = np.asarray(y_train_list, dtype=float)
    X_val = np.asarray(X_val_list, dtype=float)
    y_val = np.asarray(y_val_list, dtype=float)
    X_full = np.asarray(X_full_list, dtype=float)
    y_full = np.asarray(y_full_list, dtype=float)

    candidates = ['gbr', 'rf', 'ridge'] if algorithm == 'auto' else [algorithm]
    benchmark = []
    best_algo = None
    best_rmse = float('inf')
    best_metrics = None
    best_val_preds = None

    for algo_key in candidates:
        est = _build_estimator(algo_key)
        est.fit(X_train, y_train)
        preds = np.clip(est.predict(X_val), 0.0, None)

        mae = float(mean_absolute_error(y_val, preds))
        rmse = float(math.sqrt(mean_squared_error(y_val, preds)))
        mape = _safe_smape(y_val, preds)
        r2 = float(r2_score(y_val, preds)) if len(y_val) > 1 and np.std(y_val) > 1e-6 else 0.0

        row = {
            'algorithm': algo_key,
            'mae': round(mae, 3),
            'rmse': round(rmse, 3),
            'mape': round(mape, 2),
            'r2_score': round(r2, 4),
        }
        benchmark.append(row)

        if rmse < best_rmse:
            best_rmse = rmse
            best_algo = algo_key
            best_metrics = row
            best_val_preds = preds

    # Per-product residual std from holdout validation for calibrated prediction intervals
    global_resid_std = float(np.std(y_val - best_val_preds)) if len(y_val) > 1 else 1.0
    per_product_resid = {}
    for pid, yt, yp in zip(val_prod_ids, y_val, best_val_preds):
        per_product_resid.setdefault(pid, []).append(float(yt - yp))
    product_resid_std = {
        pid: max(float(np.std(errs)), 0.15 * product_stats[pid]['std'], 0.5)
        for pid, errs in per_product_resid.items()
    }

    # Refit champion model on 100% of available historical samples for production inference
    champion = _build_estimator(best_algo)
    champion.fit(X_full, y_full)
    feature_importances = _extract_feature_importances(champion)

    artifact = {
        'estimator': champion,
        'selected_algorithm': best_algo,
        'global_resid_std': max(global_resid_std, 0.5),
        'product_resid_std': product_resid_std,
        'feature_names': FEATURE_NAMES,
        'feature_importances': feature_importances,
    }
    buf = io.BytesIO()
    joblib.dump(artifact, buf, compress=3)
    model_b64 = base64.b64encode(buf.getvalue())

    duration = round(time.perf_counter() - t0, 3)

    return {
        'model_binary': model_b64,
        'selected_algorithm': best_algo,
        'mape': best_metrics['mape'],
        'mae': best_metrics['mae'],
        'rmse': best_metrics['rmse'],
        'r2_score': best_metrics['r2_score'],
        'training_samples': int(len(X_full_list)),
        'product_count': int(len(product_stats)),
        'training_duration_sec': duration,
        'benchmark': benchmark,
        'feature_importances': feature_importances,
    }


def load_artifact(model_b64):
    raw = base64.b64decode(model_b64)
    return joblib.load(io.BytesIO(raw))


def forecast_product_series(artifact, product_id, weeks, qtys, horizon_weeks=8):
    """Run recursive multi-step weekly forecast + historical fitted values for one product.

    Returns:
        dict with:
          - historical_rows: list of {period_start, actual_qty, predicted_qty}
          - forecast_rows: list of {period_start, predicted_qty, lower_bound, upper_bound}
          - avg_weekly_demand, forecast_total_qty, forecast_weekly_avg, demand_trend_pct, cv, resid_std
    """
    estimator = artifact['estimator']
    qtys_clean = [max(0.0, float(q)) for q in qtys]
    n = len(qtys_clean)
    if n == 0:
        raise ValueError("Empty demand series for product.")

    arr = np.asarray(qtys_clean, dtype=float)
    p_mean = float(np.mean(arr))
    p_std = float(np.std(arr))
    p_cv = float(p_std / p_mean) if p_mean > 1e-6 else 0.0
    resid_std = float(
        artifact.get('product_resid_std', {}).get(
            product_id,
            max(artifact.get('global_resid_std', 1.0), 0.25 * p_std, 0.5),
        )
    )

    # In-sample fitted values for the last 16 weeks (for crisp Actual vs Fitted chart)
    history_window = min(n, 16)
    start_hist = n - history_window
    historical_rows = []
    for idx in range(start_hist, n):
        woy = weeks[idx].isocalendar()[1]
        feat = _extract_feature_vector(qtys_clean, idx, woy, n, p_mean, p_cv)
        fitted = float(max(0.0, estimator.predict(np.asarray([feat]))[0]))
        historical_rows.append({
            'period_start': weeks[idx],
            'actual_qty': round(qtys_clean[idx], 2),
            'predicted_qty': round(fitted, 2),
            'lower_bound': round(max(0.0, fitted - 1.96 * resid_std), 2),
            'upper_bound': round(fitted + 1.96 * resid_std, 2),
        })

    # Recursive multi-step forecast for `horizon_weeks`
    working = list(qtys_clean)
    last_date = weeks[-1]
    forecast_rows = []
    total_len = n + horizon_weeks

    for step in range(1, horizon_weeks + 1):
        next_date = last_date + timedelta(days=7 * step)
        woy = next_date.isocalendar()[1]
        idx = len(working)
        feat = _extract_feature_vector(working, idx, woy, total_len, p_mean, p_cv)
        pred = float(max(0.0, estimator.predict(np.asarray([feat]))[0]))
        # Uncertainty widens gently with sqrt(step)
        margin = 1.96 * resid_std * math.sqrt(0.65 + 0.35 * step)
        lower = max(0.0, pred - margin)
        upper = pred + margin
        working.append(pred)
        forecast_rows.append({
            'period_start': next_date,
            'predicted_qty': round(pred, 2),
            'lower_bound': round(lower, 2),
            'upper_bound': round(upper, 2),
        })

    forecast_total = sum(r['predicted_qty'] for r in forecast_rows)
    forecast_weekly_avg = forecast_total / max(horizon_weeks, 1)

    recent_4 = float(np.mean(arr[-4:])) if n >= 4 else p_mean
    prev_12 = float(np.mean(arr[-16:-4])) if n >= 16 else p_mean
    if prev_12 > 1e-6:
        trend_pct = ((forecast_weekly_avg - prev_12) / prev_12) * 100.0
    else:
        trend_pct = 0.0

    # Seasonality strength (ratio of max-min monthly mean to overall mean)
    seasonality_strength = 0.0
    if p_mean > 1e-6 and n >= 12:
        month_buckets = {}
        for d, q in zip(weeks, qtys_clean):
            month_buckets.setdefault(d.month, []).append(q)
        m_avgs = [float(np.mean(v)) for v in month_buckets.values()]
        if len(m_avgs) >= 2:
            seasonality_strength = (max(m_avgs) - min(m_avgs)) / p_mean

    return {
        'historical_rows': historical_rows,
        'forecast_rows': forecast_rows,
        'avg_weekly_demand': round(recent_4, 2),
        'baseline_weekly_demand': round(p_mean, 2),
        'forecast_total_qty': round(forecast_total, 2),
        'forecast_weekly_avg': round(forecast_weekly_avg, 2),
        'demand_trend_pct': round(trend_pct, 1),
        'cv': round(p_cv, 3),
        'resid_std': round(resid_std, 2),
        'seasonality_strength': round(seasonality_strength, 3),
    }


def compute_abc_xyz_and_clusters(product_summaries):
    """Assign ABC (revenue), XYZ (volatility), and K-Means behavioral clusters.

    Args:
        product_summaries: list of dicts with:
          {'product_id', 'annual_revenue', 'cv', 'trend_pct', 'seasonality_strength'}

    Returns:
        dict keyed by product_id -> {'abc_class', 'xyz_class', 'behavior_cluster'}
    """
    if not product_summaries:
        return {}

    # ABC by cumulative revenue share
    sorted_rev = sorted(product_summaries, key=lambda x: x['annual_revenue'], reverse=True)
    total_rev = sum(max(0.0, x['annual_revenue']) for x in sorted_rev) or 1.0
    cum = 0.0
    abc_map = {}
    for idx, item in enumerate(sorted_rev):
        share_before = cum / total_rev
        cum += max(0.0, item['annual_revenue'])
        if idx == 0 or share_before < 0.75:
            abc_map[item['product_id']] = 'A'
        elif share_before < 0.93:
            abc_map[item['product_id']] = 'B'
        else:
            abc_map[item['product_id']] = 'C'

    # XYZ by Coefficient of Variation
    xyz_map = {}
    for item in product_summaries:
        cv = item['cv']
        if cv < 0.35:
            xyz_map[item['product_id']] = 'X'
        elif cv < 0.75:
            xyz_map[item['product_id']] = 'Y'
        else:
            xyz_map[item['product_id']] = 'Z'

    # K-Means Behavioral Clustering (4 archetypes when >= 4 SKUs)
    cluster_map = {}
    if len(product_summaries) >= 4:
        feats = np.asarray([
            [
                math.log1p(max(0.0, item['annual_revenue'])),
                min(item['cv'], 3.0),
                max(min(item['trend_pct'], 100.0), -100.0) / 100.0,
                min(item['seasonality_strength'], 3.0),
            ]
            for item in product_summaries
        ], dtype=float)
        scaled = StandardScaler().fit_transform(feats)
        km = KMeans(n_clusters=4, n_init=10, random_state=42)
        labels = km.fit_predict(scaled)

        # Semantically name the 4 clusters by their centroid characteristics
        centroids = km.cluster_centers_
        remaining = list(range(4))
        label_names = {}

        # Highest log-revenue centroid -> 'star'
        star_c = max(remaining, key=lambda c: centroids[c][0])
        label_names[star_c] = 'star'
        remaining.remove(star_c)

        # Highest seasonality centroid -> 'seasonal'
        seas_c = max(remaining, key=lambda c: centroids[c][3])
        label_names[seas_c] = 'seasonal'
        remaining.remove(seas_c)

        # Highest CV centroid -> 'lumpy'
        lumpy_c = max(remaining, key=lambda c: centroids[c][1])
        label_names[lumpy_c] = 'lumpy'
        remaining.remove(lumpy_c)

        # Last remaining -> 'steady'
        label_names[remaining[0]] = 'steady'

        for item, lbl in zip(product_summaries, labels):
            cluster_map[item['product_id']] = label_names[int(lbl)]
    else:
        for item in product_summaries:
            if item['seasonality_strength'] >= 0.7:
                cluster_map[item['product_id']] = 'seasonal'
            elif item['cv'] >= 0.75:
                cluster_map[item['product_id']] = 'lumpy'
            elif abc_map[item['product_id']] == 'A':
                cluster_map[item['product_id']] = 'star'
            else:
                cluster_map[item['product_id']] = 'steady'

    return {
        item['product_id']: {
            'abc_class': abc_map[item['product_id']],
            'xyz_class': xyz_map[item['product_id']],
            'behavior_cluster': cluster_map[item['product_id']],
        }
        for item in product_summaries
    }


def compute_inventory_risk(
    qty_on_hand,
    qty_incoming,
    lead_time_days,
    forecast_weekly_avg,
    forecast_total_qty,
    resid_std,
    horizon_weeks=8,
    service_level='0.95',
    today=None,
):
    """Compute AI Safety Stock, Reorder Point, Days of Supply, Stockout Risk Score, and Suggested Order Qty."""
    z = SERVICE_LEVEL_Z.get(str(service_level), 1.645)
    lead_time_days = max(int(lead_time_days or 7), 1)
    lead_time_weeks = lead_time_days / 7.0
    daily_demand = max(forecast_weekly_avg / 7.0, 0.0)

    ai_safety_stock = max(0.0, z * resid_std * math.sqrt(lead_time_weeks))
    lead_time_demand = forecast_weekly_avg * lead_time_weeks
    ai_reorder_point = lead_time_demand + ai_safety_stock

    available_stock = max(0.0, qty_on_hand) + max(0.0, qty_incoming)

    # Target stock covers lead time + review cycle (4 weeks) + safety stock
    cover_weeks = min(max(horizon_weeks / 2.0, 3.0), 6.0)
    target_stock = (forecast_weekly_avg * (lead_time_weeks + cover_weeks)) + ai_safety_stock
    recommended_order_qty = 0.0
    if available_stock < ai_reorder_point:
        recommended_order_qty = max(0.0, math.ceil(target_stock - available_stock))
    elif qty_on_hand < ai_reorder_point and qty_incoming <= 0:
        recommended_order_qty = max(0.0, math.ceil(target_stock - qty_on_hand))

    if daily_demand > 1e-4:
        days_of_supply = round(max(0.0, qty_on_hand) / daily_demand, 1)
    else:
        days_of_supply = 999.0

    stockout_date = False
    if today and days_of_supply < 365.0:
        stockout_date = today + timedelta(days=int(round(days_of_supply)))

    # Smooth stockout risk score (0..100) using standardized buffer margin
    sigma_lt = max(resid_std * math.sqrt(lead_time_weeks), 0.5)
    if forecast_weekly_avg <= 1e-4:
        risk_score = 0.0
    else:
        # Compare on-hand + 50% credit for incoming against lead-time demand + safety buffer
        effective_stock = max(0.0, qty_on_hand) + 0.5 * max(0.0, qty_incoming)
        z_buffer = (effective_stock - lead_time_demand) / sigma_lt
        # Logistic transform: z_buffer = 0 -> 65 risk, z_buffer = -1.5 -> ~92, z_buffer = +2 -> ~12
        exponent = max(min(1.15 * (z_buffer - 0.55), 50.0), -50.0)
        prob = 1.0 / (1.0 + math.exp(exponent))
        risk_score = round(min(max(prob * 100.0, 0.0), 100.0), 1)

    if risk_score >= 75.0 or (days_of_supply <= lead_time_days and forecast_weekly_avg > 0.1):
        risk_level = 'critical'
    elif risk_score >= 50.0 or (days_of_supply <= lead_time_days * 1.6 and forecast_weekly_avg > 0.1):
        risk_level = 'high'
    elif risk_score >= 25.0:
        risk_level = 'medium'
    else:
        risk_level = 'low'

    return {
        'ai_safety_stock': round(ai_safety_stock, 2),
        'ai_reorder_point': round(ai_reorder_point, 2),
        'recommended_order_qty': round(recommended_order_qty, 0),
        'days_of_supply': min(days_of_supply, 999.0),
        'stockout_date': stockout_date,
        'stockout_risk_score': risk_score,
        'risk_level': risk_level,
    }


def compute_population_drift(product_series_map, artifact, baseline_rmse=1.0):
    """Compute Population Stability Index (PSI) and rolling error drift ratio.

    Compares the most recent 8-week demand distribution against the earlier
    historical baseline across all SKUs, and evaluates recent 4-week RMSE against
    the model's holdout RMSE.
    """
    baseline_vals = []
    recent_vals = []
    recent_actuals = []
    recent_preds = []
    estimator = artifact.get('estimator') if artifact else None

    for _pid, sdata in product_series_map.items():
        qtys = [max(0.0, float(q)) for q in sdata['qtys']]
        weeks = sdata['weeks']
        n = len(qtys)
        if n < 12:
            continue
        arr = np.asarray(qtys, dtype=float)
        p_mean = float(np.mean(arr))
        p_std = float(np.std(arr))
        p_cv = float(p_std / p_mean) if p_mean > 1e-6 else 0.0
        # Normalize by SKU mean so PSI measures structural shift across mixed-scale SKUs
        scale = p_mean if p_mean > 1e-6 else 1.0
        baseline_vals.extend((arr[:-8] / scale).tolist())
        recent_vals.extend((arr[-8:] / scale).tolist())

        if estimator is not None:
            for idx in range(max(4, n - 4), n):
                woy = weeks[idx].isocalendar()[1]
                feat = _extract_feature_vector(qtys, idx, woy, n, p_mean, p_cv)
                pred = float(max(0.0, estimator.predict(np.asarray([feat]))[0]))
                recent_actuals.append(qtys[idx])
                recent_preds.append(pred)

    psi = 0.0
    if len(baseline_vals) >= 10 and len(recent_vals) >= 6:
        base_arr = np.asarray(baseline_vals, dtype=float)
        rec_arr = np.asarray(recent_vals, dtype=float)
        quantiles = np.linspace(0.0, 1.0, 7)
        edges = np.unique(np.quantile(base_arr, quantiles))
        if len(edges) >= 3:
            edges[0] = -1e9
            edges[-1] = 1e9
            base_counts, _ = np.histogram(base_arr, bins=edges)
            rec_counts, _ = np.histogram(rec_arr, bins=edges)
            eps = 1e-4
            base_pct = np.clip(base_counts / max(base_counts.sum(), 1), eps, 1.0)
            rec_pct = np.clip(rec_counts / max(rec_counts.sum(), 1), eps, 1.0)
            psi = float(np.sum((rec_pct - base_pct) * np.log(rec_pct / base_pct)))

    recent_rmse = 0.0
    drift_ratio = 1.0
    if recent_actuals:
        recent_rmse = float(math.sqrt(mean_squared_error(recent_actuals, recent_preds)))
        denom = max(float(baseline_rmse or 1.0), 0.5)
        drift_ratio = recent_rmse / denom

    if psi >= 0.25 or drift_ratio >= 1.45:
        status = 'drifted'
        summary = (
            f"Significant demand drift detected (PSI={psi:.3f}, Error Ratio={drift_ratio:.2f}x). "
            f"Retraining the Champion model is recommended."
        )
    elif psi >= 0.10 or drift_ratio >= 1.20:
        status = 'warning'
        summary = (
            f"Moderate demand regime shift observed (PSI={psi:.3f}, Error Ratio={drift_ratio:.2f}x). "
            f"Monitor upcoming weekly actuals closely."
        )
    else:
        status = 'healthy'
        summary = (
            f"Model distribution is stable (PSI={psi:.3f}, Error Ratio={drift_ratio:.2f}x). "
            f"Recent demand aligns closely with training distribution."
        )

    return {
        'psi_score': round(psi, 4),
        'recent_rmse': round(recent_rmse, 3),
        'drift_ratio': round(drift_ratio, 2),
        'drift_status': status,
        'drift_summary': summary,
    }


def simulate_what_if_scenario(
    sku_items,
    lead_time_delta_days=0,
    service_level='0.95',
    demand_lift_pct=0.0,
    horizon_weeks=8,
    today=None,
):
    """Run instant What-If supply-chain simulation across one or more SKUs."""
    lift_mult = max(0.1, 1.0 + (float(demand_lift_pct or 0.0) / 100.0))
    lt_delta = int(lead_time_delta_days or 0)

    total_base_cost = 0.0
    total_sim_cost = 0.0
    total_base_units = 0.0
    total_sim_units = 0.0
    sim_critical = 0
    sim_high = 0
    per_sku = {}

    for item in sku_items:
        base_lt = int(item.get('lead_time_days', 7) or 7)
        sim_lt = max(1, base_lt + lt_delta)
        base_wk = float(item.get('forecast_weekly_avg', 0.0))
        sim_wk = base_wk * lift_mult
        sim_total = float(item.get('forecast_total_qty', 0.0)) * lift_mult
        # Estimate residual std from baseline safety stock or 20% of weekly demand
        base_ss = float(item.get('ai_safety_stock', 0.0))
        base_z = SERVICE_LEVEL_Z.get(str(item.get('base_service_level', '0.95')), 1.645)
        est_resid = (
            base_ss / max(base_z * math.sqrt(base_lt / 7.0), 0.1)
            if base_ss > 0
            else max(base_wk * 0.2, 0.5)
        )
        sim_resid = est_resid * math.sqrt(lift_mult)

        sim_risk = compute_inventory_risk(
            qty_on_hand=item.get('qty_on_hand', 0.0),
            qty_incoming=item.get('qty_incoming', 0.0),
            lead_time_days=sim_lt,
            forecast_weekly_avg=sim_wk,
            forecast_total_qty=sim_total,
            resid_std=sim_resid,
            horizon_weeks=horizon_weeks,
            service_level=service_level,
            today=today,
        )

        unit_cost = float(item.get('unit_cost', 0.0))
        base_order = float(item.get('recommended_order_qty', 0.0))
        sim_order = float(sim_risk['recommended_order_qty'])
        base_cost = base_order * unit_cost
        sim_cost = sim_order * unit_cost

        total_base_cost += base_cost
        total_sim_cost += sim_cost
        total_base_units += base_order
        total_sim_units += sim_order

        if sim_risk['risk_level'] == 'critical':
            sim_critical += 1
        elif sim_risk['risk_level'] == 'high':
            sim_high += 1

        per_sku[item['id']] = {
            'sim_lead_time_days': sim_lt,
            'sim_weekly_avg': round(sim_wk, 1),
            'sim_safety_stock': round(sim_risk['ai_safety_stock'], 0),
            'sim_reorder_point': round(sim_risk['ai_reorder_point'], 0),
            'sim_order_qty': round(sim_order, 0),
            'sim_order_cost': round(sim_cost, 2),
            'sim_days_of_supply': sim_risk['days_of_supply'],
            'sim_stockout_date': str(sim_risk['stockout_date']) if sim_risk['stockout_date'] else '',
            'sim_risk_score': sim_risk['stockout_risk_score'],
            'sim_risk_level': sim_risk['risk_level'],
            'delta_order_qty': round(sim_order - base_order, 0),
            'delta_order_cost': round(sim_cost - base_cost, 2),
        }

    return {
        'params': {
            'lead_time_delta_days': lt_delta,
            'service_level': str(service_level),
            'demand_lift_pct': round(float(demand_lift_pct or 0.0), 1),
        },
        'portfolio': {
            'sim_critical_count': sim_critical,
            'sim_high_count': sim_high,
            'base_order_units': round(total_base_units, 0),
            'sim_order_units': round(total_sim_units, 0),
            'delta_order_units': round(total_sim_units - total_base_units, 0),
            'base_working_capital': round(total_base_cost, 2),
            'sim_working_capital': round(total_sim_cost, 2),
            'delta_working_capital': round(total_sim_cost - total_base_cost, 2),
        },
        'per_sku': per_sku,
    }


def generate_executive_briefing(summary, provider='auto', api_key=None, ollama_url=None, ollama_model='llama3.2'):
    """Generate an executive supply-chain briefing via pluggable LLM (Gemini / Ollama) or deterministic engine."""
    import json as _json
    import urllib.request

    sym = summary.get('currency_symbol', '$')
    model_name = summary.get('model_name', 'Champion Model')
    algo = summary.get('algorithm_label', 'AutoML')
    mape = summary.get('mape', 0.0)
    r2 = summary.get('r2_score', 0.0)
    crit = summary.get('critical_count', 0)
    high = summary.get('high_count', 0)
    total_skus = summary.get('total_skus', 0)
    spend = summary.get('suggested_cost', 0.0)
    rebal_count = summary.get('rebalance_count', 0)
    rebal_savings = summary.get('rebalance_savings', 0.0)
    drift_status = summary.get('drift_status', 'healthy')
    psi_score = summary.get('psi_score', 0.0)
    top_critical = summary.get('top_critical_skus', [])

    prompt = (
        "You are a VP of Supply Chain AI Advisor. Write a concise, executive 4-bullet briefing "
        "(under 180 words, plain markdown) using these live Odoo 19 ML metrics:\n"
        f"- Champion Model: {model_name} ({algo}), sMAPE={mape}%, R2={r2}, Drift={drift_status} (PSI={psi_score})\n"
        f"- Risk Exposure: {crit} Critical and {high} High-Risk SKUs out of {total_skus} tracked\n"
        f"- Suggested Replenishment Spend: {sym}{spend:,.0f}\n"
        f"- Multi-Warehouse Rebalancing Opportunities: {rebal_count} SKUs (potential zero-cost savings {sym}{rebal_savings:,.0f})\n"
        f"- Top Urgent SKUs: {_json.dumps(top_critical[:4])}\n"
        "Include concrete next actions for procurement and warehouse ops."
    )

    used_provider = 'deterministic'
    if provider in ('gemini', 'auto') and api_key:
        try:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.0-flash:generateContent?key={api_key}"
            )
            body = _json.dumps({
                'contents': [{'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': 0.3, 'maxOutputTokens': 350},
            }).encode('utf-8')
            req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = _json.loads(resp.read().decode('utf-8'))
                text = data['candidates'][0]['content']['parts'][0]['text'].strip()
                if text:
                    return {'provider': 'gemini', 'memo': text}
        except Exception:
            pass

    if provider in ('ollama', 'auto') and ollama_url:
        try:
            url = f"{ollama_url.rstrip('/')}/api/generate"
            body = _json.dumps({
                'model': ollama_model,
                'prompt': prompt,
                'stream': False,
            }).encode('utf-8')
            req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = _json.loads(resp.read().decode('utf-8'))
                text = (data.get('response') or '').strip()
                if text:
                    return {'provider': 'ollama', 'memo': text}
        except Exception:
            pass

    # Built-in deterministic executive briefing engine (always available offline & in tests)
    urgent_lines = []
    for item in top_critical[:3]:
        urgent_lines.append(
            f"{item['name']} ({item['abc_xyz']}, {item['days_of_supply']}d supply, order {int(item['order_qty'])} units)"
        )
    urgent_str = '; '.join(urgent_lines) if urgent_lines else 'No immediate stockout emergencies.'

    rebal_line = (
        f"Execute {rebal_count} zero-cost internal warehouse transfer(s) first to save {sym}{rebal_savings:,.0f} "
        f"in immediate vendor spend before releasing external RFQs."
        if rebal_count > 0
        else "No excess inter-warehouse stock available for transfer; proceed directly with consolidated vendor RFQs."
    )

    drift_line = (
        f"Model health is {drift_status.upper()} (PSI={psi_score:.3f}, sMAPE={mape}%, R²={r2}). "
        + ("Schedule an immediate AutoML retrain to recalibrate for recent demand shifts."
           if drift_status != 'healthy'
           else "Forecast calibration remains reliable for automated replenishment.")
    )

    memo = (
        f"### Executive Supply-Chain Briefing — {model_name}\n\n"
        f"1. **Stockout Exposure:** {crit} Critical and {high} High-Risk SKUs detected across {total_skus} monitored items. "
        f"Top priorities: {urgent_str}\n"
        f"2. **Working Capital & Rebalancing:** Total recommended replenishment spend is **{sym}{spend:,.0f}**. {rebal_line}\n"
        f"3. **ML Model & Drift Health:** Champion **{algo}** — {drift_line}\n"
        f"4. **Recommended Action Plan:** (a) Trigger inter-warehouse transfers for rebalancable SKUs, "
        f"(b) Run Batch Create RFQs for remaining Critical/High items, and (c) Sync AI Reorder Rules to lock in updated safety buffers."
    )
    return {'provider': used_provider, 'memo': memo}
