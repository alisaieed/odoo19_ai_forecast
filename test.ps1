param(
    [string]$Database = "odoo19_ai_forecast"
)

Set-Location $PSScriptRoot
$OdooCore = "D:\MyProjects\Odoo\odoo19-core"
& "$OdooCore\.venv\Scripts\python.exe" "$OdooCore\odoo\odoo-bin" -c "$PSScriptRoot\config\odoo.conf" -d $Database -u ai_inventory_forecast,ai_audit_guard --stop-after-init --test-tags /ai_inventory_forecast,/ai_audit_guard --log-level=test
