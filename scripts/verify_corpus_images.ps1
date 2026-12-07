param(
    [Parameter(Mandatory=$true)][string]$ModelDirectory,
    [switch]$WithoutPgvector
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$weights = (Resolve-Path -LiteralPath $ModelDirectory).Path
if (!(Test-Path -LiteralPath (Join-Path $weights 'e5-761b726d/model_quantized.onnx'))) {
    throw 'Pass the models directory from a persistent Agent data volume.'
}
$connectorSource = (Resolve-Path (Join-Path $root '../connector/connector_app')).Path
$key = 'corpus-acceptance-local-only-key'
$pass = [guid]::NewGuid().ToString('N')
$suffix = [guid]::NewGuid().ToString('N').Substring(0,10)
$network = "radar-corpus-$suffix"
$database = "radar-db-$suffix"
$connector = "radar-connector-$suffix"
$dbImage = if ($WithoutPgvector) {'postgres:16'} else {'pgvector/pgvector:pg16'}
$pgCheck = if ($WithoutPgvector) {'0'} else {'1'}
function Invoke-Docker {
    & docker @args
    if ($LASTEXITCODE -ne 0) {throw "Docker operation failed: $($args[0])"}
}
Invoke-Docker network create --internal $network | Out-Null
try {
    Invoke-Docker run --rm -d --name $database --network $network --network-alias db --tmpfs /var/lib/postgresql/data -e "POSTGRES_PASSWORD=$pass" -e POSTGRES_DB=radar_semantic_pilot_fixture $dbImage | Out-Null
    $ready = $false
    for ($i=0; $i -lt 60; $i++) {
        docker exec $database pg_isready -h 127.0.0.1 -q
        if ($LASTEXITCODE -eq 0) {$ready=$true;break}
        Start-Sleep -Seconds 1
    }
    if (!$ready) {throw 'Temporary PostgreSQL did not start'}
    Invoke-Docker exec $database createdb -U postgres radar_changes_source_fixture
    $agentDb="postgresql+psycopg://postgres:${pass}@db/radar_semantic_pilot_fixture"
    $sourceDb="postgresql+psycopg://postgres:${pass}@db/radar_changes_source_fixture"
    Invoke-Docker run --rm -d --no-healthcheck --platform linux/arm64 --name $connector --network $network --network-alias connector -e "CONNECTOR_DATABASE_URL=$sourceDb" -e "CONNECTOR_TOKEN=$key" -e CONNECTOR_WRITE_MODE=report_only lynnachen/radar-connector:1.1.0-arm64 | Out-Null
    $ready = $false
    # Probe the same HTTP endpoint from the native DB container. On x86/QEMU,
    # repeatedly launching another ARM Python health process competes with startup.
    for ($i=0; $i -lt 120; $i++) {
        $health=docker exec $database bash -c 'exec 3<>/dev/tcp/connector/8080 && printf "GET /health HTTP/1.0\r\n\r\n" >&3 && cat <&3' 2>$null
        if ($LASTEXITCODE -eq 0 -and ($health -join ' ') -match '200 OK') {$ready=$true;break}
        Start-Sleep -Seconds 2
    }
    if (!$ready) {
        docker logs --tail 12 $connector
        throw 'Temporary ARM64 Connector did not answer HTTP /health'
    }
    Invoke-Docker run --rm --no-healthcheck --platform linux/arm64 --network $network --entrypoint python --tmpfs '/data:rw,mode=1777' -e PYTHONPATH=/fixture -e AGENT_DATA_DIR=/data -e OPENBLAS_NUM_THREADS=1 -e TOKENIZERS_PARALLELISM=false -e HF_ENDPOINT=http://127.0.0.1:1 -e "RADAR_DISPOSABLE_PILOT_DB=$agentDb" -e "RADAR_DISPOSABLE_SOURCE_DB=$sourceDb" -e "RADAR_TEST_REQUIRE_PGVECTOR=$pgCheck" -e RADAR_TEST_CONNECTOR_URL=http://connector:8080/v1 --mount "type=bind,source=$weights,target=/data/models,readonly" --mount "type=bind,source=$PSScriptRoot,target=/qa,readonly" --mount "type=bind,source=$connectorSource,target=/fixture/connector_app,readonly" lynnachen/radar-agent:0.5.1-arm64 -u /qa/verify_corpus.py
} finally {
    foreach ($name in @($connector,$database)) {
        if ((docker ps -q --filter "name=^/${name}$")) {docker stop $name | Out-Null}
    }
    docker network rm $network | Out-Null
}
