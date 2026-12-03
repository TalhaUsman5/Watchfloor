# Set up ExCyTIn-Bench for Watchfloor on Windows: pinned SecRL submodule, data, 8 MySQL containers,
# read-only users, health check. Idempotent; -Force recreates the containers.
# -Incidents incident_5,incident_39 builds/checks only those (one at a time on low-memory machines).
param([switch]$Force, [string[]]$Incidents = @())
$ErrorActionPreference = 'Stop'
$Root  = Resolve-Path "$PSScriptRoot\.."
$SecRL = Join-Path $Root 'third_party\SecRL'
$DbDir = Join-Path $SecRL 'secgym\database'
$Url   = 'https://huggingface.co/datasets/anandmudgerikar/excytin-bench/resolve/main/data_anonymized.tar.gz'
$Pin   = 'a1b234f7a846133f08b7b5e1614c5c63b96f3b5c'

Set-Location $Root
git submodule update --init third_party/SecRL
if ((git -C $SecRL rev-parse HEAD) -ne $Pin) { throw 'SecRL not at pinned commit' }
uv sync
if ($LASTEXITCODE) { throw 'uv sync failed' }

$Tar = Join-Path $DbDir 'data_anonymized.tar.gz'
if (-not (Test-Path (Join-Path $DbDir 'data_anonymized'))) {
    if (-not (Test-Path $Tar)) { curl.exe -fL -C - -o $Tar $Url; if ($LASTEXITCODE) { throw 'download failed' } }
    tar.exe -xzf $Tar -C $DbDir
    if ($LASTEXITCODE) { throw 'extract failed' }
}

docker pull mysql:9.0
if ($LASTEXITCODE) { throw 'docker pull failed' }

$Mitre = Join-Path $Root 'data\mitre\enterprise-attack.json'
if (-not (Test-Path $Mitre)) { curl.exe -fL -o $Mitre https://raw.githubusercontent.com/mitre-attack/attack-stix-data/master/enterprise-attack/enterprise-attack.json; if ($LASTEXITCODE) { throw 'MITRE download failed' } }

# Same commands as SecRL's scripts/setup_docker.sh, run with our venv's Python.
# Name -> port, same as SecRL's ATTACKS. (String keys: an int index into [ordered]@{} is positional.)
$All = [ordered]@{ 'incident_5'='3306'; 'incident_38'='3307'; 'incident_34'='3308'; 'incident_39'='3309';
                         'incident_55'='3310'; 'incident_134'='3311'; 'incident_166'='3312'; 'incident_322'='3313' }
$Py = Join-Path $Root '.venv\Scripts\python.exe'
$env:PYTHONPATH = $SecRL; $env:PYTHONUTF8 = '1'
Push-Location $SecRL
try {
    $Names = if ($Incidents.Count) { $Incidents | ForEach-Object { $_ -split ',' } | Where-Object { $_ } } else { $All.Keys }
    foreach ($name in $Names) {
        if (-not $All.Contains($name)) { throw "unknown incident $name" }
        $port = $All[$name]
        docker inspect $name *> $null
        if ($LASTEXITCODE -eq 0 -and -not $Force) { Write-Host "$name exists, skipping"; continue }
        & $Py secgym/database/setup_database.py --csv "data_anonymized/incidents/$name" --port $port `
            --sql_file "sql_files/$name.sql" --container_name $name --respawn
        if ($LASTEXITCODE) { throw "setup_database failed for $name" }
    }
} finally { Pop-Location }

if ($Incidents.Count) { uv run python scripts/bench_admin.py all --incidents ($Names -join ',') }
else { uv run python scripts/bench_admin.py all }
if ($LASTEXITCODE) { throw 'health check failed' }
