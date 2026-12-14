Set-Location $PSScriptRoot
$OdooCore = "D:\MyProjects\odoo19-core"
& "$OdooCore\.venv\Scripts\python.exe" "$OdooCore\odoo\odoo-bin" -c "$PSScriptRoot\config\odoo.conf" --dev=reload,xml
