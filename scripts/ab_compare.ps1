param(
    [Parameter(Mandatory = $true)][string]$SectorId,
    [Parameter(Mandatory = $true)][string]$SnapshotId,
    [Parameter(Mandatory = $true)][double]$AglM,
    [Parameter(Mandatory = $true)][int]$UavCount,
    [string]$BaseUrl = $(if ($env:API_BASE_URL) { $env:API_BASE_URL.TrimEnd('/') } else { 'http://127.0.0.1:8000' })
)

$ErrorActionPreference = 'Stop'
$body = @{
    sector_id = $SectorId
    snapshot_id = $SnapshotId
    agl_m = $AglM
    uav_count = $UavCount
} | ConvertTo-Json

Invoke-RestMethod -Method Post -Uri "$($BaseUrl.TrimEnd('/'))/api/v1/patrol/ab-compare" -ContentType 'application/json' -Body $body -TimeoutSec 30
