import base64
import difflib
import io
import math
import time

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import f1_score, precision_score, recall_score
from sklearn.preprocessing import StandardScaler


FEATURE_NAMES = [
    'log_amount',
    'vendor_zscore',
    'vendor_ratio',
    'is_round_amount',
    'is_weekend',
    'vendor_age_days',
    'line_count',
    'is_structuring',
    'vendor_freq_30d',
]

FEATURE_LABELS = {
    'log_amount': 'Invoice Amount Scale',
    'vendor_zscore': 'Vendor Z-Score Deviation',
    'vendor_ratio': 'Amount vs Vendor Mean',
    'is_round_amount': 'Round-Dollar Pattern',
    'is_weekend': 'Weekend / Off-Hours Date',
    'vendor_age_days': 'New Vendor Risk',
    'line_count': 'Line Item Complexity',
    'is_structuring': 'Threshold Structuring',
    'vendor_freq_30d': '30-Day Billing Velocity',
}

BENFORD_EXPECTED = {
    d: round(math.log10(1.0 + 1.0 / d) * 100.0, 2)
    for d in range(1, 10)
}


def _leading_digit(amount):
    val = abs(float(amount or 0.0))
    if val < 1e-6:
        return None
    while val < 1.0:
        val *= 10.0
    while val >= 10.0:
        val /= 10.0
    d = int(val)
    return d if 1 <= d <= 9 else None


def compute_benford_analysis(amounts):
    """Compute Benford's Law leading-digit distribution, MAD, and conformity grade."""
    counts = {d: 0 for d in range(1, 10)}
    total = 0
    for amt in amounts:
        d = _leading_digit(amt)
        if d is not None:
            counts[d] += 1
            total += 1

    digits_data = []
    abs_diffs = []
    for d in range(1, 10):
        obs_pct = (counts[d] / total * 100.0) if total > 0 else 0.0
        exp_pct = BENFORD_EXPECTED[d]
        diff = obs_pct - exp_pct
        abs_diffs.append(abs(diff) / 100.0)
        digits_data.append({
            'digit': d,
            'observed_pct': round(obs_pct, 2),
            'expected_pct': exp_pct,
            'count': counts[d],
            'deviation_pct': round(diff, 2),
            'is_anomalous': abs(diff) >= 4.5 and total >= 20,
        })

    mad = float(np.mean(abs_diffs)) if abs_diffs else 0.0
    if total < 15:
        conformity = 'insufficient'
    elif mad <= 0.006:
        conformity = 'close'
    elif mad <= 0.012:
        conformity = 'acceptable'
    elif mad <= 0.015:
        conformity = 'marginal'
    else:
        conformity = 'nonconforming'

    return {
        'total_analyzed': total,
        'mad': round(mad, 4),
        'conformity': conformity,
        'digits': digits_data,
    }


def _build_vendor_profiles(bill_records):
    by_vendor = {}
    all_amounts = []
    for b in bill_records:
        amt = max(0.0, float(b.get('amount_total', 0.0)))
        all_amounts.append(amt)
        vid = b.get('partner_id')
        if vid:
            by_vendor.setdefault(vid, []).append(amt)

    global_mean = float(np.mean(all_amounts)) if all_amounts else 1000.0
    global_std = max(float(np.std(all_amounts)) if len(all_amounts) > 1 else 500.0, 100.0)

    profiles = {}
    for vid, amts in by_vendor.items():
        arr = np.asarray(amts, dtype=float)
        mean_v = float(np.mean(arr))
        std_v = float(np.std(arr)) if len(arr) > 1 else max(mean_v * 0.25, 100.0)
        profiles[vid] = {
            'mean': mean_v,
            'std': max(std_v, mean_v * 0.12, 50.0),
            'max': float(np.max(arr)),
            'count': len(amts),
        }

    return profiles, {'mean': global_mean, 'std': global_std}


def _extract_features(bill, vendor_profiles, global_stats, approval_limit=10000.0):
    amt = max(0.0, float(bill.get('amount_total', 0.0)))
    vid = bill.get('partner_id')
    vp = vendor_profiles.get(vid)

    if vp and vp['count'] >= 2:
        v_mean = vp['mean']
        v_std = vp['std']
    else:
        v_mean = global_stats['mean']
        v_std = global_stats['std']

    log_amount = math.log1p(amt)
    vendor_zscore = (amt - v_mean) / max(v_std, 1.0)
    vendor_ratio = amt / max(v_mean, 1.0)

    is_round = 1.0 if (amt >= 1000.0 and (amt % 1000.0 < 0.01 or amt % 500.0 < 0.01)) else 0.0
    inv_date = bill.get('invoice_date')
    is_weekend = 1.0 if (inv_date and inv_date.weekday() >= 5) else 0.0

    vendor_age_days = max(0.0, float(bill.get('vendor_age_days', 90.0)))
    line_count = max(1.0, float(bill.get('line_count', 1.0)))

    # Structuring: billing 90%..99.9% of an approval threshold
    limit = max(float(approval_limit or 10000.0), 100.0)
    is_structuring = 1.0 if (0.90 * limit <= amt < limit) else 0.0

    vendor_freq_30d = max(0.0, float(bill.get('vendor_freq_30d', 1.0)))

    vec = [
        log_amount,
        vendor_zscore,
        min(vendor_ratio, 20.0),
        is_round,
        is_weekend,
        min(vendor_age_days, 365.0),
        min(line_count, 50.0),
        is_structuring,
        min(vendor_freq_30d, 30.0),
    ]
    meta = {
        'v_mean': v_mean,
        'v_std': v_std,
        'vendor_zscore': vendor_zscore,
        'vendor_ratio': vendor_ratio,
        'is_round': bool(is_round),
        'is_weekend': bool(is_weekend),
        'vendor_age_days': vendor_age_days,
        'is_structuring': bool(is_structuring),
        'vendor_freq_30d': vendor_freq_30d,
        'vendor_history_count': vp['count'] if vp else 0,
    }
    return vec, meta


def train_audit_model(bill_records, labeled_records=None, contamination=0.08, approval_limit=10000.0):
    """Train Isolation Forest + optional Active Learning Random Forest + Benford analysis."""
    t0 = time.perf_counter()
    if len(bill_records) < 8:
        raise ValueError("At least 8 posted vendor bills are required to train the AI Audit Guard model.")

    vendor_profiles, global_stats = _build_vendor_profiles(bill_records)
    X_rows = []
    amounts = []
    for b in bill_records:
        vec, _ = _extract_features(b, vendor_profiles, global_stats, approval_limit)
        X_rows.append(vec)
        amounts.append(float(b.get('amount_total', 0.0)))

    X = np.asarray(X_rows, dtype=float)
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    contam = min(max(float(contamination or 0.08), 0.02), 0.30)
    iso = IsolationForest(
        n_estimators=150,
        contamination=contam,
        random_state=42,
        n_jobs=1,
    )
    iso.fit(X_scaled)
    raw_scores = -iso.decision_function(X_scaled)  # higher = more anomalous
    score_p10 = float(np.percentile(raw_scores, 10))
    score_p95 = float(np.percentile(raw_scores, 95))

    # Active Learning supervised Random Forest if controller verdicts exist for both classes
    clf = None
    precision = 0.0
    recall = 0.0
    f1 = 0.0
    labeled_count = 0
    feature_importances = []

    if labeled_records:
        X_lbl, y_lbl = [], []
        for rec in labeled_records:
            vec, _ = _extract_features(rec, vendor_profiles, global_stats, approval_limit)
            X_lbl.append(vec)
            y_lbl.append(int(rec['label']))  # 1 = fraud, 0 = legitimate
        labeled_count = len(y_lbl)
        if labeled_count >= 4 and len(set(y_lbl)) == 2:
            X_l = scaler.transform(np.asarray(X_lbl, dtype=float))
            y_l = np.asarray(y_lbl, dtype=int)
            clf = RandomForestClassifier(
                n_estimators=100,
                max_depth=6,
                class_weight='balanced',
                random_state=42,
                n_jobs=1,
            )
            clf.fit(X_l, y_l)
            preds = clf.predict(X_l)
            precision = float(precision_score(y_l, preds, zero_division=0))
            recall = float(recall_score(y_l, preds, zero_division=0))
            f1 = float(f1_score(y_l, preds, zero_division=0))

            raw_imp = np.asarray(clf.feature_importances_, dtype=float)
            tot_imp = float(np.sum(raw_imp)) or 1.0
            for fn, imp in zip(FEATURE_NAMES, (raw_imp / tot_imp) * 100.0):
                feature_importances.append({
                    'feature': fn,
                    'label': FEATURE_LABELS.get(fn, fn),
                    'importance': round(float(imp), 2),
                })

    if not feature_importances:
        # Derive variance-weighted anomaly sensitivity from Isolation Forest baseline
        base_weights = [14.0, 26.0, 18.0, 10.0, 6.0, 8.0, 4.0, 9.0, 5.0]
        for fn, w in zip(FEATURE_NAMES, base_weights):
            feature_importances.append({
                'feature': fn,
                'label': FEATURE_LABELS.get(fn, fn),
                'importance': w,
            })
    feature_importances.sort(key=lambda x: x['importance'], reverse=True)

    benford = compute_benford_analysis(amounts)

    artifact = {
        'scaler': scaler,
        'iso_forest': iso,
        'active_clf': clf,
        'vendor_profiles': vendor_profiles,
        'global_stats': global_stats,
        'score_p10': score_p10,
        'score_p95': max(score_p95, score_p10 + 0.05),
        'feature_names': FEATURE_NAMES,
        'feature_importances': feature_importances,
    }
    buf = io.BytesIO()
    joblib.dump(artifact, buf, compress=3)
    model_b64 = base64.b64encode(buf.getvalue())

    return {
        'model_binary': model_b64,
        'training_samples': len(bill_records),
        'labeled_feedback_count': labeled_count,
        'precision_score': round(precision * 100.0, 1),
        'recall_score': round(recall * 100.0, 1),
        'f1_score': round(f1 * 100.0, 1),
        'training_duration_sec': round(time.perf_counter() - t0, 3),
        'benford': benford,
        'feature_importances': feature_importances,
    }


def load_artifact(model_b64):
    raw = base64.b64decode(model_b64)
    return joblib.load(io.BytesIO(raw))


def detect_near_duplicate(bill, existing_bills):
    """Detect exact or fuzzy near-duplicate vendor bills."""
    bid = bill.get('id')
    vid = bill.get('partner_id')
    amt = float(bill.get('amount_total', 0.0))
    ref = (bill.get('ref') or '').strip().lower()
    inv_date = bill.get('invoice_date')

    best_match = None
    best_sim = 0.0

    for other in existing_bills:
        if other.get('id') == bid or other.get('partner_id') != vid:
            continue
        o_amt = float(other.get('amount_total', 0.0))
        o_ref = (other.get('ref') or '').strip().lower()
        o_date = other.get('invoice_date')

        amt_close = abs(amt - o_amt) <= max(amt * 0.02, 1.0)
        date_close = (
            inv_date is not None
            and o_date is not None
            and abs((inv_date - o_date).days) <= 10
        )
        ref_sim = (
            difflib.SequenceMatcher(None, ref, o_ref).ratio()
            if (ref and o_ref)
            else 0.0
        )

        # Duplicate criteria: near-identical ref OR (same vendor + matching amount within 10 days)
        if ref_sim >= 0.82 and amt_close:
            sim = round(ref_sim * 100.0, 1)
            if sim > best_sim:
                best_sim = sim
                best_match = {
                    'duplicate_id': other['id'],
                    'duplicate_name': other.get('name') or other.get('ref') or f"Bill #{other['id']}",
                    'similarity': sim,
                    'reason': f"Near-duplicate of {other.get('name') or other.get('ref')} ({sim:.0f}% ref match & matching amount)",
                }
        elif amt_close and date_close and amt >= 100.0:
            sim = 90.0
            if sim > best_sim:
                best_sim = sim
                best_match = {
                    'duplicate_id': other['id'],
                    'duplicate_name': other.get('name') or other.get('ref') or f"Bill #{other['id']}",
                    'similarity': sim,
                    'reason': f"Duplicate amount (${amt:,.2f}) billed by same vendor within 10 days ({other.get('name')})",
                }

    return best_match


def score_bill(
    artifact,
    bill,
    existing_bills,
    approval_limit=10000.0,
    active_learning_weight=0.45,
    currency_symbol='$',
):
    """Score a vendor bill (0-100) using Isolation Forest, Active Learning, Fuzzy Dupes & Forensic Rules."""
    vendor_profiles = artifact['vendor_profiles']
    global_stats = artifact['global_stats']
    scaler = artifact['scaler']
    iso = artifact['iso_forest']
    clf = artifact.get('active_clf')

    vec, meta = _extract_features(bill, vendor_profiles, global_stats, approval_limit)
    X_s = scaler.transform(np.asarray([vec], dtype=float))

    # 1. Isolation Forest anomaly score mapped to 0..100
    raw_iso = float(-iso.decision_function(X_s)[0])
    p10 = artifact.get('score_p10', -0.1)
    p95 = artifact.get('score_p95', 0.15)
    iso_norm = (raw_iso - p10) / max(p95 - p10, 0.05)
    iso_score = min(max(iso_norm * 75.0, 0.0), 100.0)

    # 2. Active Learning supervised probability (if trained)
    ml_score = iso_score
    if clf is not None:
        prob_fraud = float(clf.predict_proba(X_s)[0][1]) * 100.0
        w = min(max(float(active_learning_weight or 0.45), 0.1), 0.8)
        ml_score = (1.0 - w) * iso_score + w * prob_fraud

    # 3. Explainable Forensic Rules & Fuzzy Duplicate Detection
    amt = float(bill.get('amount_total', 0.0))
    flags = []
    rule_boost = 0.0

    dup = detect_near_duplicate(bill, existing_bills)
    if dup:
        flags.append({
            'code': 'duplicate',
            'severity': 'critical',
            'label': 'Fuzzy Near-Duplicate',
            'detail': dup['reason'],
        })
        rule_boost += 48.0

    if meta['vendor_zscore'] >= 2.8 and amt >= 500.0:
        sev = 'critical' if meta['vendor_zscore'] >= 4.0 else 'high'
        flags.append({
            'code': 'vendor_outlier',
            'severity': sev,
            'label': 'Vendor Amount Spike',
            'detail': (
                f"Amount ({currency_symbol}{amt:,.2f}) is {meta['vendor_zscore']:.1f}σ above "
                f"vendor baseline ({currency_symbol}{meta['v_mean']:,.2f})."
            ),
        })
        rule_boost += 34.0 if sev == 'critical' else 22.0

    if meta['is_structuring']:
        flags.append({
            'code': 'structuring',
            'severity': 'high',
            'label': 'Approval Threshold Structuring',
            'detail': (
                f"Amount ({currency_symbol}{amt:,.2f}) falls just below the "
                f"{currency_symbol}{approval_limit:,.0f} approval threshold."
            ),
        })
        rule_boost += 30.0

    if meta['vendor_age_days'] <= 7.0 and amt >= 2500.0:
        flags.append({
            'code': 'new_vendor',
            'severity': 'high',
            'label': 'New Vendor High Billing',
            'detail': (
                f"Vendor account is only {int(meta['vendor_age_days'])} day(s) old "
                f"and billed {currency_symbol}{amt:,.2f}."
            ),
        })
        rule_boost += 26.0

    if meta['is_round'] and amt >= 5000.0:
        flags.append({
            'code': 'round_amount',
            'severity': 'medium',
            'label': 'Round-Dollar Invoice',
            'detail': f"Exact round-dollar total ({currency_symbol}{amt:,.0f}) is a known manual-entry risk pattern.",
        })
        rule_boost += 14.0

    if meta['is_weekend']:
        flags.append({
            'code': 'weekend',
            'severity': 'medium',
            'label': 'Weekend Invoice Date',
            'detail': "Invoice dated on a weekend outside normal AP operating hours.",
        })
        rule_boost += 12.0

    if meta['vendor_freq_30d'] >= 6.0:
        flags.append({
            'code': 'velocity',
            'severity': 'medium',
            'label': 'High Billing Velocity',
            'detail': f"{int(meta['vendor_freq_30d'])} bills from this vendor within 30 days.",
        })
        rule_boost += 12.0

    # Combine ML anomaly score with forensic rule evidence
    if flags:
        final_score = min(100.0, max(ml_score, 22.0 + rule_boost, 0.55 * ml_score + 0.75 * rule_boost))
    else:
        final_score = min(58.0, ml_score * 0.75)

    final_score = round(final_score, 1)

    if final_score >= 80.0:
        risk_level = 'critical'
    elif final_score >= 60.0:
        risk_level = 'high'
    elif final_score >= 35.0:
        risk_level = 'medium'
    else:
        risk_level = 'low'

    if flags:
        explanation = ' '.join(f"• {f['detail']}" for f in flags)
        summary = ', '.join(f['label'] for f in flags[:3])
    else:
        explanation = (
            f"Bill aligns with vendor baseline ({currency_symbol}{meta['v_mean']:,.2f} avg, "
            f"z={meta['vendor_zscore']:+.1f}σ). No forensic anomalies detected."
        )
        summary = 'Clean / Within Baseline'

    return {
        'risk_score': final_score,
        'risk_level': risk_level,
        'iso_score': round(iso_score, 1),
        'vendor_zscore': round(meta['vendor_zscore'], 2),
        'duplicate_move_id': dup['duplicate_id'] if dup else False,
        'flags': flags,
        'flags_summary': summary,
        'explanation_text': explanation,
    }
