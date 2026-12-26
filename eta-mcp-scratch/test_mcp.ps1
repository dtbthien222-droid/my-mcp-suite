$ErrorActionPreference = "Stop"

$exe = "C:\Tools\eta-mcp\EtaMcp.exe"
$testOut = Join-Path $PSScriptRoot "test_out"
if (Test-Path $testOut) { Remove-Item $testOut -Recurse -Force }
New-Item -ItemType Directory -Path $testOut -Force | Out-Null

$etaPath = Join-Path $testOut "test_project.eta"
$xlsxPath = Join-Path $testOut "test_export.xlsx"
$reimportEta = Join-Path $testOut "test_reimport.eta"
$dgexAnGiang = "C:\DuToanEta\Data\TinhTP\AnGiang\DonGia\AnGiang_2021XD_DG2372_V2.dgex"

$reqs = @(
    @{ jsonrpc = "2.0"; id = 1; method = "initialize"; params = @{ protocolVersion = "2024-11-05"; capabilities = @{}; clientInfo = @{ name = "test"; version = "1.0" } } },
    @{ jsonrpc = "2.0"; method = "notifications/initialized" },
    @{ jsonrpc = "2.0"; id = 2; method = "tools/list" },
    @{ jsonrpc = "2.0"; id = 3; method = "tools/call"; params = @{ name = "eta_health"; arguments = @{} } },
    @{ jsonrpc = "2.0"; id = 4; method = "tools/call"; params = @{ name = "eta_list_provinces"; arguments = @{ filter = "AnGiang"; include_files = $true } } },
    @{ jsonrpc = "2.0"; id = 5; method = "tools/call"; params = @{ name = "eta_search_dinhmuc"; arguments = @{ dgex_path_or_province = $dgexAnGiang; code = "AB.111"; limit = 3 } } },
    @{ jsonrpc = "2.0"; id = 6; method = "tools/call"; params = @{ name = "eta_get_haophi"; arguments = @{ dgex_path_or_province = $dgexAnGiang; cong_tac_id = "AB.11111"; include_sub_mix = $true } } },
    @{ jsonrpc = "2.0"; id = 7; method = "tools/call"; params = @{ name = "eta_search_vattu"; arguments = @{ keyword = "Xi măng"; limit = 3 } } },
    @{ jsonrpc = "2.0"; id = 8; method = "tools/call"; params = @{ name = "eta_create_project"; arguments = @{
        path = $etaPath; name = "Test Project"; tinh_tp = "AnGiang"; dgex_path = $dgexAnGiang; overwrite = $true;
        hang_muc = @(@{ id = "HM1"; name = "Phần móng"; items = @(
            @{ ma = "AB.11111"; kl = 10.5 },
            @{ ma = "CUSTOM.01"; ten = "Công tác tùy chỉnh"; don_vi = "m2"; kl = 5.0; dg_vl = 100000; dg_nc = 50000; dg_m = 20000 }
        ) })
    } } },
    @{ jsonrpc = "2.0"; id = 9; method = "tools/call"; params = @{ name = "eta_open_project"; arguments = @{ path = $etaPath } } },
    @{ jsonrpc = "2.0"; id = 10; method = "tools/call"; params = @{ name = "eta_get_boq"; arguments = @{ path = $etaPath; hang_muc = "0"; offset = 0; limit = 20 } } },
    @{ jsonrpc = "2.0"; id = 11; method = "tools/call"; params = @{ name = "eta_upsert_items"; arguments = @{
        path = $etaPath; hang_muc = "0"; dgex_path = $dgexAnGiang;
        items = @(@{ match_by = "ma"; ma = "CUSTOM.01"; kl = 8.0 })
    } } },
    @{ jsonrpc = "2.0"; id = 12; method = "tools/call"; params = @{ name = "eta_calculate_summary"; arguments = @{
        path = $etaPath; dgex_path = $dgexAnGiang; tl_gian_tiep_pct = 7.3; tl_thu_nhap_pct = 5.5; vat_pct = 8.0
    } } },
    @{ jsonrpc = "2.0"; id = 13; method = "tools/call"; params = @{ name = "eta_export_excel"; arguments = @{
        eta_path = $etaPath; xlsx_path = $xlsxPath; dgex_path = $dgexAnGiang
    } } },
    @{ jsonrpc = "2.0"; id = 14; method = "tools/call"; params = @{ name = "eta_import_excel"; arguments = @{
        xlsx_path = $xlsxPath; eta_path = $reimportEta; project_name = "Reimport"; tinh_tp = "AnGiang"; dgex_path = $dgexAnGiang; overwrite = $true
    } } },
    @{ jsonrpc = "2.0"; id = 15; method = "tools/call"; params = @{ name = "eta_app_status"; arguments = @{} } }
)

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $exe
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
$psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8

$proc = [System.Diagnostics.Process]::Start($psi)
foreach ($r in $reqs) {
    $json = $r | ConvertTo-Json -Depth 12 -Compress
    $proc.StandardInput.WriteLine($json)
}
$proc.StandardInput.Close()

$stdout = $proc.StandardOutput.ReadToEnd()
$stderr = $proc.StandardError.ReadToEnd()
$proc.WaitForExit()

if ($stderr) {
    Write-Host "STDERR:" -ForegroundColor Yellow
    Write-Host $stderr
}

$lines = $stdout -split "`r?`n" | Where-Object { $_.Trim() -ne "" }
Write-Host "Received $($lines.Count) JSON-RPC responses (exit=$($proc.ExitCode))"

$byId = @{}
foreach ($l in $lines) {
    $obj = $l | ConvertFrom-Json
    $byId[[int]$obj.id] = $obj
}

function Assert-ToolOk($id, $label) {
    $resp = $byId[$id]
    if (-not $resp) { throw "Missing response id=$id ($label)" }
    if ($resp.error) { throw "JSON-RPC error on id=$id ($label): $($resp.error.message)" }
    if ($resp.result.isError) { throw "Tool isError=true on id=$id ($label): $($resp.result.content[0].text)" }
    $txt = $resp.result.content[0].text
    Write-Host "PASS [$id] $label" -ForegroundColor Green
    return ($txt | ConvertFrom-Json)
}

if ($byId[1].result.serverInfo.name -ne "eta-mcp") { throw "initialize failed" }
Write-Host "PASS [1] initialize" -ForegroundColor Green

$toolCount = $byId[2].result.tools.Count
if ($toolCount -ne 18) { throw "Expected 18 tools, got $toolCount" }
Write-Host "PASS [2] tools/list ($toolCount tools)" -ForegroundColor Green

$h = Assert-ToolOk 3 "eta_health"
if (-not $h.ok -or -not $h.tdvt_ok) { throw "Health check failed" }

$p = Assert-ToolOk 4 "eta_list_provinces"
if ($p.count -lt 1) { throw "No provinces returned" }

$dm = Assert-ToolOk 5 "eta_search_dinhmuc"
if ($dm.count -lt 1) { throw "No dinhmuc returned" }
Write-Host "  Sample DM: $($dm.items[0].id) - $($dm.items[0].name) (VL=$($dm.items[0].gia_vl), NC=$($dm.items[0].gia_nc), M=$($dm.items[0].gia_m))"

$hp = Assert-ToolOk 6 "eta_get_haophi"
Write-Host "  HaoPhi count for AB.11111: $($hp.hao_phi_count)"

$vt = Assert-ToolOk 7 "eta_search_vattu"
if ($vt.count -lt 1) { throw "No vattu returned" }

$cp = Assert-ToolOk 8 "eta_create_project"
Write-Host "  Created .eta: $($cp.name), HM=$($cp.hang_muc[0].name), Direct=$($cp.hang_muc[0].total_direct)"

$op = Assert-ToolOk 9 "eta_open_project"
if ($op.hang_muc[0].item_count -ne 2) { throw "Expected 2 items in opened .eta" }

$boq = Assert-ToolOk 10 "eta_get_boq"
if ($boq.total_items -ne 2) { throw "Expected 2 BOQ items" }

$up = Assert-ToolOk 11 "eta_upsert_items"
if (-not (Test-Path ($etaPath + ".bak"))) { throw "Backup .bak not created" }
Write-Host "  Upserted item, new total_direct=$($up.total_direct)"

$sum = Assert-ToolOk 12 "eta_calculate_summary"
Write-Host "  Summary Gxd=$($sum.tong_hop_kinh_phi.chi_phi_xd_sau_thue_Gxd), VatTuCount=$($sum.tong_hop_vat_tu_count)"

$exp = Assert-ToolOk 13 "eta_export_excel"
if (-not (Test-Path $xlsxPath)) { throw "Exported xlsx missing" }

$imp = Assert-ToolOk 14 "eta_import_excel"
if ($imp.hang_muc[0].item_count -ne 2) { throw "Expected 2 items after Excel re-import, got $($imp.hang_muc[0].item_count)" }

$st = Assert-ToolOk 15 "eta_app_status"
Write-Host "  Running ETA processes: $($st.running_count)"

Remove-Item $testOut -Recurse -Force
Write-Host "ALL TESTS PASSED!" -ForegroundColor Cyan
