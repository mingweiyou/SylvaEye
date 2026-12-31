param([switch]$CaptureLiangshan)

$ErrorActionPreference = 'Stop'
if ($CaptureLiangshan) {
    Push-Location (Join-Path $PSScriptRoot '..')
    try {
        @'
import json
import os
import sqlite3
from app.core.config import Settings
from app.db.migrations import initialize_database
from app.sector_ingest import ingest_snapshot

settings = Settings()
connection = sqlite3.connect(":memory:")
initialize_database(connection)
try:
    result = ingest_snapshot(connection, settings, "liangshan-teaching", "liangshan_teaching_v1", online=True)
    snapshot = result["snapshot"]
    print(json.dumps({"snapshot_id": snapshot.manifest["snapshot_id"], "center": [102.1, 27.1], "projected_crs": "EPSG:32648", "width_m": 4000, "dem_online": result["source_states"]["dem"]["source_mode"] == "online", "verified_source": snapshot.manifest["verified_source"], "teaching_example": snapshot.teaching_example, "firms_token_present": bool(os.getenv(settings.firms_api_token_env)), "sources": result["source_states"], "degradation_reasons": result["degradation_reasons"]}, ensure_ascii=False))
finally:
    connection.close()
'@ | python -
        if ($LASTEXITCODE -ne 0) { throw 'Liangshan capture failed' }
    } finally {
        Pop-Location
    }
    return
}
$baseUrl = if ($env:API_BASE_URL) { $env:API_BASE_URL.TrimEnd('/') } else { 'http://127.0.0.1:8000' }
$health = Invoke-WebRequest -UseBasicParsing -Uri "$baseUrl/api/v1/health" -TimeoutSec 8
if ($health.StatusCode -ne 200) { throw "GET /api/v1/health returned $($health.StatusCode)" }
try {
    Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$baseUrl/api/v1/sectors/ingest" -ContentType 'application/json' -Body '{}' -TimeoutSec 8 | Out-Null
    throw 'POST /api/v1/sectors/ingest with {} unexpectedly succeeded'
} catch {
    if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 422) {
        $validationStatus = 422
    } else {
        throw
    }
}
try {
    Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$baseUrl/api/v1/patrol/plan" -ContentType 'application/json' -Body '{}' -TimeoutSec 8 | Out-Null
    throw 'POST /api/v1/patrol/plan with {} unexpectedly succeeded'
} catch {
    if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 422) {
        $planStatus = 422
    } else {
        throw
    }
}
$healthBody = $health.Content | ConvertFrom-Json
$report = [ordered]@{
    checked_at = (Get-Date).ToUniversalTime().ToString('o')
    base_url = $baseUrl
    health_status = $health.StatusCode
    database = $healthBody.database
    algorithm_version = $healthBody.algorithm_version
    empty_plan_status = $planStatus
    empty_ingest_status = $validationStatus
}
$reportPath = Join-Path $PSScriptRoot '..\frontend\test-results\live-probe.json'
New-Item -ItemType Directory -Force -Path (Split-Path $reportPath) | Out-Null
$report | ConvertTo-Json | Set-Content -Encoding utf8 $reportPath
$report | ConvertTo-Json
