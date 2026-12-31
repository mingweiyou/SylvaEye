param(
    [Parameter(Mandatory = $true)][string]$SectorId,
    [string]$SnapshotId,
    [string]$BaseUrl = $(if ($env:API_BASE_URL) { $env:API_BASE_URL.TrimEnd('/') } else { 'http://127.0.0.1:8000' })
)

$ErrorActionPreference = 'Stop'
$root = $BaseUrl.TrimEnd('/')
$health = Invoke-RestMethod -Method Get -Uri "$root/api/v1/health" -TimeoutSec 15
$payload = @{ sector_id = $SectorId; mode = 'online_preferred' }
if ($SnapshotId) { $payload.snapshot_id = $SnapshotId }
$ingest = Invoke-RestMethod -Method Post -Uri "$root/api/v1/sectors/ingest" -ContentType 'application/json' -Body ($payload | ConvertTo-Json) -TimeoutSec 60

[ordered]@{
    checked_at = (Get-Date).ToUniversalTime().ToString('o')
    base_url = $root
    health = $health
    ingest = $ingest
    notice = '在线结果仅表示服务实际返回的数据；缺少凭据或外部服务不可用时保留响应中的降级状态。'
} | ConvertTo-Json -Depth 20
