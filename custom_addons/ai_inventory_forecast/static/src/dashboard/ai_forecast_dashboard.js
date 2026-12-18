/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class AiForecastDashboard extends Component {
    static template = "ai_inventory_forecast.Dashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.state = useState({
            loading: true,
            retraining: false,
            generatingMemo: false,
            showMemo: false,
            showWhatIf: false,
            simRunning: false,
            simLeadTimeDelta: 0,
            simDemandLift: 0,
            simServiceLevel: "0.95",
            simResult: null,
            riskFilter: "all",
            searchQuery: "",
            selectedForecastId: false,
            hoveredIdx: null,
            data: null,
        });

        onWillStart(async () => {
            await this.loadData();
        });
    }

    async loadData(selectedId = null) {
        this.state.loading = true;
        try {
            const targetId = selectedId !== null ? selectedId : this.state.selectedForecastId;
            const data = await this.orm.call(
                "ai.forecast.dashboard",
                "get_dashboard_data",
                [this.state.riskFilter, targetId || false]
            );
            this.state.data = data;
            if (data.selected_forecast) {
                this.state.selectedForecastId = data.selected_forecast.id;
            }
            if (data.model && data.model.service_level_raw && !this.state.showWhatIf) {
                this.state.simServiceLevel = data.model.service_level_raw;
            }
        } catch (err) {
            this.notification.add(err.message || "Failed to load AI Forecast Dashboard", {
                type: "danger",
            });
        } finally {
            this.state.loading = false;
        }
    }

    get filteredForecasts() {
        if (!this.state.data || !this.state.data.forecasts) {
            return [];
        }
        const q = (this.state.searchQuery || "").trim().toLowerCase();
        if (!q) {
            return this.state.data.forecasts;
        }
        return this.state.data.forecasts.filter(
            (f) =>
                (f.product_name || "").toLowerCase().includes(q) ||
                (f.abc_xyz || "").toLowerCase().includes(q) ||
                (f.cluster || "").toLowerCase().includes(q) ||
                (f.rebalance_source_name || "").toLowerCase().includes(q)
        );
    }

    get selectedSimSku() {
        if (!this.state.showWhatIf || !this.state.simResult || !this.state.selectedForecastId) {
            return null;
        }
        const perSku = this.state.simResult.per_sku || {};
        return perSku[this.state.selectedForecastId] || perSku[String(this.state.selectedForecastId)] || null;
    }

    get chartGeometry() {
        const sel = this.state.data && this.state.data.selected_forecast;
        if (!sel || !sel.series || !sel.series.length) {
            return null;
        }
        const series = sel.series;
        const W = 760;
        const H = 260;
        const padL = 48;
        const padR = 20;
        const padT = 22;
        const padB = 34;
        const plotW = W - padL - padR;
        const plotH = H - padT - padB;

        const liftMult = this.state.showWhatIf
            ? Math.max(0.1, 1.0 + Number(this.state.simDemandLift || 0) / 100.0)
            : 1.0;

        let maxVal = 1;
        for (const pt of series) {
            const simVal = pt.type === "forecast" ? (pt.predicted || 0) * liftMult : 0;
            maxVal = Math.max(maxVal, pt.actual || 0, pt.predicted || 0, pt.upper || 0, simVal);
        }
        maxVal = Math.ceil(maxVal * 1.15);

        const n = series.length;
        const xFor = (i) => padL + (n > 1 ? (i / (n - 1)) * plotW : plotW / 2);
        const yFor = (v) => padT + plotH - (Math.max(0, v) / maxVal) * plotH;

        const points = series.map((pt, i) => {
            const simPred = pt.type === "forecast" ? Number((pt.predicted * liftMult).toFixed(2)) : null;
            return {
                ...pt,
                idx: i,
                x: Number(xFor(i).toFixed(1)),
                yActual: pt.actual !== null ? Number(yFor(pt.actual).toFixed(1)) : null,
                yPred: Number(yFor(pt.predicted).toFixed(1)),
                yLower: Number(yFor(pt.lower).toFixed(1)),
                yUpper: Number(yFor(pt.upper).toFixed(1)),
                simPred,
                ySim: simPred !== null ? Number(yFor(simPred).toFixed(1)) : null,
            };
        });

        const actualPts = points.filter((p) => p.yActual !== null);
        const actualPath = actualPts
            .map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x},${p.yActual}`)
            .join(" ");

        const predPath = points
            .map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x},${p.yPred}`)
            .join(" ");

        const firstForecastIdx = points.findIndex((p) => p.type === "forecast");
        const bandPts =
            firstForecastIdx > 0
                ? points.slice(firstForecastIdx - 1)
                : points.filter((p) => p.type === "forecast");

        let bandPath = "";
        if (bandPts.length >= 2) {
            const topEdge = bandPts
                .map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x},${p.yUpper}`)
                .join(" ");
            const bottomEdge = [...bandPts]
                .reverse()
                .map((p) => `L${p.x},${p.yLower}`)
                .join(" ");
            bandPath = `${topEdge} ${bottomEdge} Z`;
        }

        // What-If Scenario dashed curve (only when simulator active and demand lift != 0)
        let simPath = "";
        if (this.state.showWhatIf && Math.abs(Number(this.state.simDemandLift || 0)) > 0.1) {
            const simPts = points.filter((p) => p.ySim !== null);
            if (simPts.length >= 1) {
                const anchor = firstForecastIdx > 0 ? points[firstForecastIdx - 1] : null;
                const pathParts = anchor ? [`M${anchor.x},${anchor.yPred}`] : [];
                simPts.forEach((p, idx) => {
                    const cmd = !anchor && idx === 0 ? "M" : "L";
                    pathParts.push(`${cmd}${p.x},${p.ySim}`);
                });
                simPath = pathParts.join(" ");
            }
        }

        const dividerX = firstForecastIdx >= 0 ? points[firstForecastIdx].x : null;

        const yTicks = [0, 0.25, 0.5, 0.75, 1.0].map((frac) => {
            const val = Math.round(maxVal * frac);
            return {
                val,
                y: Number(yFor(val).toFixed(1)),
            };
        });

        const step = Math.max(1, Math.floor(n / 6));
        const xTicks = points.filter((p, i) => i % step === 0 || i === n - 1);

        return {
            W,
            H,
            padL,
            padR,
            padT,
            padB,
            points,
            actualPts,
            actualPath,
            predPath,
            bandPath,
            simPath,
            dividerX,
            yTicks,
            xTicks,
        };
    }

    get hoveredPoint() {
        const geom = this.chartGeometry;
        if (!geom || this.state.hoveredIdx === null) {
            return null;
        }
        return geom.points[this.state.hoveredIdx] || null;
    }

    async onSelectFilter(filterKey) {
        this.state.riskFilter = filterKey;
        await this.loadData();
    }

    async onSelectForecast(forecastId) {
        this.state.selectedForecastId = forecastId;
        this.state.hoveredIdx = null;
        await this.loadData(forecastId);
    }

    onHoverPoint(idx) {
        this.state.hoveredIdx = idx;
    }

    onLeaveChart() {
        this.state.hoveredIdx = null;
    }

    async onToggleWhatIf() {
        this.state.showWhatIf = !this.state.showWhatIf;
        if (this.state.showWhatIf && !this.state.simResult) {
            await this.runWhatIfSimulation();
        }
    }

    async onWhatIfChange() {
        await this.runWhatIfSimulation();
    }

    async onResetWhatIf() {
        this.state.simLeadTimeDelta = 0;
        this.state.simDemandLift = 0;
        this.state.simServiceLevel =
            (this.state.data && this.state.data.model && this.state.data.model.service_level_raw) || "0.95";
        await this.runWhatIfSimulation();
    }

    async runWhatIfSimulation() {
        this.state.simRunning = true;
        try {
            const res = await this.orm.call("ai.forecast.dashboard", "action_run_what_if", [
                Number(this.state.simLeadTimeDelta || 0),
                String(this.state.simServiceLevel || "0.95"),
                Number(this.state.simDemandLift || 0),
            ]);
            this.state.simResult = res;
        } catch (err) {
            this.notification.add(err.message || "What-If simulation failed.", { type: "danger" });
        } finally {
            this.state.simRunning = false;
        }
    }

    async onToggleMemo() {
        this.state.showMemo = !this.state.showMemo;
        if (
            this.state.showMemo &&
            this.state.data &&
            this.state.data.model &&
            !this.state.data.model.executive_memo
        ) {
            await this.onGenerateMemo();
        }
    }

    async onGenerateMemo() {
        this.state.generatingMemo = true;
        try {
            const res = await this.orm.call("ai.forecast.dashboard", "action_generate_memo", []);
            if (res.status === "ok" && this.state.data && this.state.data.model) {
                this.state.data.model.executive_memo = res.memo;
                this.state.data.model.executive_memo_provider = res.provider;
                this.state.data.model.executive_memo_at = res.generated_at;
                this.state.showMemo = true;
            }
        } catch (err) {
            this.notification.add(err.message || "Failed to generate Executive AI Briefing.", {
                type: "danger",
            });
        } finally {
            this.state.generatingMemo = false;
        }
    }

    async onRetrainChampion() {
        this.state.retraining = true;
        try {
            await this.orm.call("ai.forecast.dashboard", "action_retrain_champion", []);
            this.notification.add(
                "Champion ML model retrained, drift checked & all SKU forecasts refreshed!",
                { type: "success" }
            );
            await this.loadData();
            if (this.state.showWhatIf) {
                await this.runWhatIfSimulation();
            }
        } catch (err) {
            this.notification.add(err.message || "Model retraining failed.", {
                type: "danger",
            });
        } finally {
            this.state.retraining = false;
        }
    }

    async onCreateRfq(forecastId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        try {
            const res = await this.orm.call(
                "ai.forecast.dashboard",
                "action_create_rfq_for_forecast",
                [forecastId]
            );
            if (res.status === "ok") {
                this.notification.add(`Created RFQ ${res.po_name}`, { type: "success" });
                await this.loadData();
            } else {
                this.notification.add(res.message || "Could not create RFQ", { type: "warning" });
            }
        } catch (err) {
            this.notification.add(err.message || "Failed to create RFQ", { type: "danger" });
        }
    }

    async onCreateTransfer(forecastId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        try {
            const res = await this.orm.call(
                "ai.forecast.dashboard",
                "action_create_transfer_for_forecast",
                [forecastId]
            );
            if (res.status === "ok") {
                this.notification.add(`Created Internal Transfer ${res.picking_name}`, {
                    type: "success",
                });
                await this.loadData();
            } else {
                this.notification.add(res.message || "Could not create internal transfer", {
                    type: "warning",
                });
            }
        } catch (err) {
            this.notification.add(err.message || "Failed to create internal transfer", {
                type: "danger",
            });
        }
    }

    async onSyncRule(forecastId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        try {
            await this.orm.call(
                "ai.forecast.dashboard",
                "action_sync_orderpoint_for_forecast",
                [forecastId]
            );
            this.notification.add("Native Odoo Reorder Rule synced with AI bounds.", {
                type: "success",
            });
            await this.loadData();
        } catch (err) {
            this.notification.add(err.message || "Failed to sync reorder rule", {
                type: "danger",
            });
        }
    }

    onOpenForecastForm(forecastId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "ai.demand.forecast",
            res_id: forecastId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    onOpenPurchaseOrder(poId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "purchase.order",
            res_id: poId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    onOpenTransferPicking(pickingId, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "stock.picking",
            res_id: pickingId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    onOpenBatchWizard() {
        this.action.doAction("ai_inventory_forecast.action_ai_replenishment_wizard");
    }

    onOpenModelRegistry() {
        this.action.doAction("ai_inventory_forecast.action_ai_forecast_model");
    }

    formatNumber(val) {
        return Number(val || 0).toLocaleString(undefined, { maximumFractionDigits: 1 });
    }

    formatCurrency(val) {
        const sym = (this.state.data && this.state.data.currency_symbol) || "$";
        const num = Number(val || 0);
        const sign = num < 0 ? "-" : "";
        return `${sign}${sym}${Math.abs(num).toLocaleString(undefined, {
            minimumFractionDigits: 0,
            maximumFractionDigits: 0,
        })}`;
    }
}

registry.category("actions").add("ai_inventory_forecast.dashboard", AiForecastDashboard);
