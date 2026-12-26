param(
    [switch]$NoPush,
    [string]$CommitMessage = ""
)

$ErrorActionPreference = "Continue"
$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

$mappings = @(
    # --- 6 Rust MCPs ---
    @("C:\Tools\adapt-mcp-rs", "adapt-mcp-rs"),
    @("C:\Tools\blender-mcp-rs", "blender-mcp-rs"),
    @("C:\Tools\office-fast-mcp", "office-fast-mcp"),
    @("C:\Tools\reaper-mcp-rs", "reaper-mcp-rs"),
    @("C:\Tools\roblox-studio-rs", "roblox-studio-rs"),
    @("C:\Tools\windows-mcp-rs", "windows-mcp-rs"),

    # --- 23 Python / C# / Node / BIM MCPs ---
    @("C:\Tools\adapt-mcp", "adapt-mcp"),
    @("C:\Tools\Autocad-MCP", "Autocad-MCP"),
    @("C:\Tools\blender-mcp-local", "blender-mcp-local"),
    @("C:\Tools\camofox-mcp-local", "camofox-mcp-local"),
    @("C:\Tools\csi-mcp", "csi-mcp"),
    @("C:\Tools\docx-mcp-local", "docx-mcp-local"),
    @("C:\Tools\ETABS-mcp", "ETABS-mcp"),
    @("C:\Tools\etabs-mcp-david-mamani", "etabs-mcp-david-mamani"),
    @("C:\Tools\eta-mcp", "eta-mcp"),
    @("C:\Users\Th28\.gemini\antigravity\scratch\eta-mcp", "eta-mcp-scratch"),
    @("C:\Tools\maghonemi-blender-mcp", "maghonemi-blender-mcp"),
    @("C:\Tools\mcp-blender-agent", "mcp-blender-agent"),
    @("C:\Tools\MS-Procject-MCP", "MS-Procject-MCP"),
    @("C:\Users\Th28\.gemini\antigravity\scratch\Office-Word-MCP-Server", "Office-Word-MCP-Server"),
    @("C:\Tools\pdf2takeoff", "pdf2takeoff"),
    @("C:\Tools\ppt-mcp-local", "ppt-mcp-local"),
    @("C:\Tools\rea-mcp-local", "rea-mcp-local"),
    @("C:\Tools\reaper-mcp", "reaper-mcp"),
    @("C:\Users\Th28\.gemini\antigravity\scratch\REVIT_MCP_study", "REVIT_MCP_study"),
    @("C:\Users\Th28\.gemini\antigravity\scratch\RevitCortex", "RevitCortex"),
    @("C:\Tools\robloxstudio-mcp", "robloxstudio-mcp"),
    @("C:\Users\Th28\.gemini\antigravity\scratch\rvt-mcp", "rvt-mcp"),
    @("C:\Tools\windows-mcp-local", "windows-mcp-local")
)

$xd = @(
    ".git","target","node_modules",".venv",".venv.*","venv","env","__pycache__",
    "bin","obj","dist","build","dist-node",".vs",".idea","publish","out",".next",".nuxt",
    ".cargo","packages","Debug","Release","x64","x86",".pytest_cache",".mypy_cache",
    ".ruff_cache",".uv"
)

$xf = @(
    "*.exe","*.msi","*.dll","*.pdb","*.lib","*.so","*.dylib",
    "*.zip","*.7z","*.rar","*.tar","*.gz",
    "*.mp4","*.mkv","*.mov","*.avi","*.iso",
    "*.onnx","*.pt","*.safetensors","*.ckpt",
    "*.blend","*.blend1","*.db","*.sqlite","*.sqlite3","*.log",
    ".env",".env.*","*.pem","*.key",
    "*.nupkg","*.whl","*.jar","*.class"
)

Write-Host "=== Syncing $($mappings.Count) source MCP folders into $repoRoot ==="

$summary = @()
foreach ($m in $mappings) {
    $src = $m[0]
    $name = $m[1]
    $dst = Join-Path $repoRoot $name

    if (-not (Test-Path $src)) {
        $summary += [PSCustomObject]@{ Folder=$name; Source=$src; Status="MISSING"; Files=0; SizeMB=0 }
        continue
    }

    $rcArgs = @($src, $dst, "/MIR", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/XD") + $xd + @("/XF") + $xf
    & robocopy @rcArgs | Out-Null
    $rc = $LASTEXITCODE
    if ($rc -ge 8) {
        $summary += [PSCustomObject]@{ Folder=$name; Source=$src; Status="ERR($rc)"; Files=0; SizeMB=0 }
    } else {
        $summary += [PSCustomObject]@{ Folder=$name; Source=$src; Status="OK"; Files=0; SizeMB=0 }
    }
}

# Export manifests for 2 venv-only MCP folders
$venvOnly = @(
    @{ Name="docling-mcp-local"; Src="C:\Tools\docling-mcp-local"; Install="uv pip install -r requirements.txt  # or pip install docling-mcp" },
    @{ Name="notebooklm-mcp-local"; Src="C:\Tools\notebooklm-mcp-local"; Install="uv pip install -r requirements.txt  # or pip install notebooklm-mcp-cli" }
)
foreach ($vo in $venvOnly) {
    $dstDir = Join-Path $repoRoot $vo.Name
    New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
    $pyExe = Join-Path $vo.Src ".venv\Scripts\python.exe"
    $reqs = @()
    if (Test-Path $pyExe) {
        $pipOut = & $pyExe -m pip freeze 2>$null
        if ($LASTEXITCODE -eq 0 -and $pipOut) {
            $reqs = $pipOut | Sort-Object
        }
    }
    if ($reqs.Count -eq 0) {
        $spDir = Join-Path $vo.Src ".venv\Lib\site-packages"
        if (Test-Path $spDir) {
            $reqs = Get-ChildItem -Path $spDir -Directory -Filter "*.dist-info" -ErrorAction SilentlyContinue | ForEach-Object {
                $meta = Join-Path $_.FullName "METADATA"
                if (Test-Path $meta) {
                    $lines = Get-Content $meta -TotalCount 25 -ErrorAction SilentlyContinue
                    $pkgName = ($lines | Where-Object { $_ -match '^Name:\s*(.+)$' } | Select-Object -First 1) -replace '^Name:\s*', ''
                    $pkgVer  = ($lines | Where-Object { $_ -match '^Version:\s*(.+)$' } | Select-Object -First 1) -replace '^Version:\s*', ''
                    if ($pkgName -and $pkgVer) { "$($pkgName.Trim())==$($pkgVer.Trim())" }
                }
            } | Sort-Object -Unique
        }
    }
    $reqPath = Join-Path $dstDir "requirements.txt"
    [System.IO.File]::WriteAllLines($reqPath, [string[]]$reqs, (New-Object System.Text.UTF8Encoding($false)))
    $readmePath = Join-Path $dstDir "README.md"
    $readmeContent = @"
# $($vo.Name)

Thu mục gốc (`$($vo.Src)`) chỉ chứa môi trường ảo `.venv/`.
Danh sách gói Python đầy đủ được xuất tự động vào `requirements.txt` ($($reqs.Count) gói).

## Khôi phục môi trường
``````powershell
$($vo.Install)
``````
"@
    [System.IO.File]::WriteAllText($readmePath, $readmeContent, (New-Object System.Text.UTF8Encoding($false)))
    $summary += [PSCustomObject]@{ Folder=$vo.Name; Source=$vo.Src; Status="OK_MANIFEST"; Files=2; SizeMB=0 }
}

# Export sanitized mcp_config.example.json
$cfgSrc = "C:\Users\Th28\.gemini\config\mcp_config.json"
if (Test-Path $cfgSrc) {
    $cfgJson = Get-Content $cfgSrc -Raw | ConvertFrom-Json
    $secretKeyRegex = '(?i)(key|token|secret|pass|auth|cookie|cred)'
    if ($cfgJson.mcpServers) {
        foreach ($srvProp in $cfgJson.mcpServers.PSObject.Properties) {
            $srv = $srvProp.Value
            if ($srv.env) {
                foreach ($envProp in $srv.env.PSObject.Properties) {
                    if ($envProp.Name -match $secretKeyRegex) {
                        $envProp.Value = "YOUR_SECRET_HERE"
                    }
                }
            }
        }
    }
    $cfgDst = Join-Path $repoRoot "mcp_config.example.json"
    $cfgJson | ConvertTo-Json -Depth 10 | Set-Content -Path $cfgDst -Encoding UTF8
    Write-Host "EXPORTED: mcp_config.example.json (sanitized)"
}

# Remove any staged file > 25 MB (never touches originals)
$removedLarge = @()
Get-ChildItem -Path $repoRoot -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\\.git\\' -and $_.Length -gt 25MB } |
    ForEach-Object {
        $rel = $_.FullName.Substring($repoRoot.Length + 1)
        $mb = [math]::Round($_.Length / 1MB, 2)
        Remove-Item -Path $_.FullName -Force -ErrorAction SilentlyContinue
        $removedLarge += "$rel ($mb MB)"
        Write-Host "REMOVED_LARGE: $rel ($mb MB)"
    }

# Compute folder stats & drop empty source folders
foreach ($row in $summary) {
    if ($row.Status -like "OK*") {
        $dst = Join-Path $repoRoot $row.Folder
        $files = Get-ChildItem -Path $dst -Recurse -File -ErrorAction SilentlyContinue
        $cnt = ($files | Measure-Object).Count
        if ($cnt -eq 0) {
            Remove-Item -Path $dst -Recurse -Force -ErrorAction SilentlyContinue
            $row.Status = "EMPTY_REMOVED"
        } else {
            $bytes = ($files | Measure-Object -Property Length -Sum).Sum
            $row.Files = $cnt
            $row.SizeMB = [math]::Round($bytes / 1MB, 2)
        }
    }
}

# Secret scan & redact on staged copy only
$secretPattern = '(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|nvapi-[A-Za-z0-9_-]{20,}|gsk_[A-Za-z0-9]{20,}|AIzaSy[A-Za-z0-9_-]{20,}|sk-proj-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{20,})'
$textExt = @(".py",".rs",".cs",".ts",".tsx",".js",".jsx",".mjs",".cjs",".json",".toml",".yaml",".yml",".md",".txt",".ps1",".bat",".cmd",".sh",".xml",".csproj",".sln",".cfg",".ini",".conf",".html",".css",".scss",".sql",".lua",".c",".cpp",".h",".hpp",".go",".java")
$redacted = @()

Get-ChildItem -Path $repoRoot -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\\.git\\' -and $_.Name -ne 'sync-mcp.ps1' -and $_.Length -lt 5MB -and ($textExt -contains $_.Extension.ToLower()) } |
    ForEach-Object {
        try {
            $content = [System.IO.File]::ReadAllText($_.FullName)
            if ($content -match $secretPattern) {
                $rel = $_.FullName.Substring($repoRoot.Length + 1)
                $cnt = ([regex]::Matches($content, $secretPattern)).Count
                $newContent = [regex]::Replace($content, $secretPattern, "YOUR_API_KEY_HERE")
                [System.IO.File]::WriteAllText($_.FullName, $newContent, (New-Object System.Text.UTF8Encoding($false)))
                $redacted += "$rel ($cnt)"
            }
        } catch { }
    }

Write-Host "`n=== SUMMARY ==="
$active = $summary | Where-Object { $_.Status -like "OK*" } | Sort-Object Folder
$active | Format-Table Folder, Files, SizeMB, Status -AutoSize
$other = $summary | Where-Object { $_.Status -notlike "OK*" }
if ($other) {
    Write-Host "=== SKIPPED / ERRORS ==="
    $other | Format-Table Folder, Status, Source -AutoSize
}

$totalFiles = ($active | Measure-Object -Property Files -Sum).Sum
$totalMB = [math]::Round(($active | Measure-Object -Property SizeMB -Sum).Sum, 2)
Write-Host ("TOTAL_ACTIVE_FOLDERS={0} TOTAL_FILES={1} TOTAL_MB={2}" -f $active.Count, $totalFiles, $totalMB)
Write-Host ("REMOVED_LARGE_COUNT={0}" -f $removedLarge.Count)
Write-Host ("REDACTED_FILES_COUNT={0}" -f $redacted.Count)
if ($redacted.Count -gt 0) {
    $redacted | ForEach-Object { Write-Host "REDACTED: $_" }
}

if ($NoPush) {
    Write-Host "`n[-NoPush] Local sync complete. Review changes before committing."
    exit 0
}

Set-Location $repoRoot
git add -A
$pending = git status --porcelain
if (-not $pending) {
    Write-Host "`nNo changes to commit. Repository is already up to date."
    exit 0
}

if (-not $CommitMessage) {
    $CommitMessage = "Sync all MCP servers ($(Get-Date -Format 'yyyy-MM-dd HH:mm'))"
}
git commit -q -m $CommitMessage
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

git push origin main
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "`nPush complete!"
