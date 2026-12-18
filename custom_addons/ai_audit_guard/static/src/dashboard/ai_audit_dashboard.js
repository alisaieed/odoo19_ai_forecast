/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class AiAuditDashboard extends Component {
    static template = "ai_audit_guard.Dashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.state = useState({
            loading: true,
            retraining: false,
            scanning: false,
            stateFilter: "pending_review",
            searchQuery: "",
            selectedCaseId: false,
            hoveredDigit: null,
            data: null,
        });

        onWillStart(async () => {
            await this.loadData();
        });
    }

    async loadData(selectedId = null) {
        this.state.loading = true;
        try {
            const targetId = selectedId !== null ? selectedId : this.state.selectedCaseId;
            const data = await this.orm.call(
                "ai.audit.dashboard",
                "get_dashboard_data",
                [this.state.stateFilter, targetId || false]
            );
            this.state.data = data;
            if (data.selected_case) {
                this.state.selectedCaseId = data.selected_case.id;
            }
        } catch (err) {
            this.notification.add(err.message || "Failed to load AI Audit Guard Dashboard", {
                type: "danger",
            });
        } finally {
            this.state.loading = false;
        }
    }

    get filteredCases() {
        if (!this.state.data || !this.state.data.cases) {
            return [];
        }
        const q = (this.state.searchQuery || "").trim().toLowerCase();
        if (!q) {
            return this.state.data.cases;
        }
        return this.state.data.cases.filter(
            (c) =>
                (c.vendor_name || "").toLowerCase().includes(q) ||
                (c.bill_name || "").toLowerCase().includes(q) ||
                (c.bill_ref || "").toLowerCase().includes(q) ||
                (c.flags_summary || "").toLowerCase().includes(q)
        );
    }

    get benfordGeometry() {
        const benford = this.state.data && this.state.data.benford;
        if (!benford || !benford.digits || !benford.digits.length) {
            return null;
        }
        const W = 680;
        const H = 225;
        const padL = 42;
        const padR = 16;
        const padT = 18;
        const padB = 30;
        const plotW = W - padL - padR;
        const plotH = H - padT - padB;

        let maxPct = 36;
        for (const d of benford.digits) {
            maxPct = Math.max(maxPct, d.observed_pct || 0, d.expected_pct || 0);
        }
        maxPct = Math.ceil(maxPct / 5) * 5;

        const n = benford.digits.length;
        const slotW = plotW / n;
        const barW = Math.min(38, slotW * 0.56);
        const yFor = (v) => padT + plotH - (Math.max(0, v) / maxPct) * plotH;

        const bars = benford.digits.map((d, i) => {
            const cx = padL + slotW * i + slotW / 2;
            const yObs = Number(yFor(d.observed_pct).toFixed(1));
            const yExp = Number(yFor(d.expected_pct).toFixed(1));
            const baseH = padT + plotH;
            return {
                ...d,
                cx: Number(cx.toFixed(1)),
                barX: Number((cx - barW / 2).toFixed(1)),
                barW: Number(barW.toFixed(1)),
                barY: yObs,
                barH: Number(Math.max(1, baseH - yObs).toFixed(1)),
                yExp,
            };
        });

        const expPath = bars
            .map((b, idx) => `${idx === 0 ? "M" : "L"}${b.cx},${b.yExp}`)
            .join(" ");

        const yTicks = [0, 10, 20, 30, maxPct]
            .filter((v, idx, arr) => arr.indexOf(v) === idx && v <= maxPct)
            .map((val) => ({ val, y: Number(yFor(val).toFixed(1)) }));

        return { W, H, padL, padR, padT, padB, bars, expPath, yTicks };
    }

    get hoveredDigitInfo() {
        const geom = this.benfordGeometry;
        if (!geom || this.state.hoveredDigit === null) {
            return null;
        }
        return geom.bars.find((b) => b.digit === this.state.hoveredDigit) || null;
    }

    onHoverDigit(digit) {
        this.state.hoveredDigit = digit;
    }

    onLeaveBenford() {
        this.state.hoveredDigit = null;
    }

    async onSelectFilter(filterKey) {
        this.state.stateFilter = filterKey;
        await this.loadData();
    }

    async onSelectCase(caseId) {
        this.state.selectedCaseId = caseId;
        await this.loadData(caseId);
    }

    async onScanDrafts() {
        this.state.scanning = true;
        try {
            await this.orm.call("ai.audit.dashboard", "action_scan_drafts", []);
            this.notification.add("Draft vendor bills scanned for forensic anomalies.", {
                type: "success",
            });
            await this.loadData();
        } catch (err) {
            this.notification.add(err.message || "Scan failed", { type: "danger" });
        } finally {
            this.state.scanning = false;
        }
    }

    async onRetrainActiveLearning() {
        this.state.retraining = true;
        try {
            await this.orm.call("ai.audit.dashboard", "action_retrain_and_scan", []);
            this.notification.add(
                "Isolation Forest + Active Learning model retrained with latest Controller verdicts!",
                { type: "success" }
            );
            await this.loadData();
        } catch (err) {
            this.notification.add(err.message || "Retraining failed", { type: "danger" });
        } finally {
            this.state.retraining = false;
        }
    }

    async onVerdict(caseId, verdict, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        try {
            await this.orm.call("ai.audit.dashboard", "action_verdict_case", [caseId, verdict]);
            const label =
                verdict === "fraud"
                    ? "Confirmed as Fraud & Blocked (added to Active Learning)"
                    : "Verified Legitimate & Unblocked (added to Active Learning)";
            this.notification.add(label, { type: verdict === "fraud" ? "warning" : "success" });
            await this.loadData();
        } catch (err) {
            this.notification.add(err.message || "Action failed", { type: "danger" });
        }
    }

    onOpenCase(caseId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "ai.audit.case",
            res_id: caseId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    onOpenBill(moveId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "account.move",
            res_id: moveId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    onOpenModelRegistry() {
        this.action.doAction("ai_audit_guard.action_ai_audit_model");
    }

    formatCurrency(val) {
        const sym = (this.state.data && this.state.data.currency_symbol) || "$";
        return `${sym}${Number(val || 0).toLocaleString(undefined, {
            minimumFractionDigits: 0,
            maximumFractionDigits: 0,
        })}`;
    }
}

registry.category("actions").add("ai_audit_guard.dashboard", AiAuditDashboard);
