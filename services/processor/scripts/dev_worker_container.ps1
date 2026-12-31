<#
.SYNOPSIS
  Build / preview / cut over the local gis-processor Worker container for the v1.13 data workshop.

.DESCRIPTION
  The local Worker is started with plain `docker run` (not docker compose). This script reproduces the
  exact runtime parameters of the running `gis-processor` container (read-only rootfs, tmpfs for
  /app/work and /tmp, cap-drop ALL, no-new-privileges, network deploy_default, 127.0.0.1:9090) and adds
  the data workshop wiring:

    -v <repo>/services/console-server/data/toolbox:/app/toolbox
    -e TOOLBOX_DATA_DIR=/app/toolbox
    -e TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules

  Secrets (DB_PASSWORD, S3 keys, RABBITMQ password) are taken from the repository .env via
  `--env-file`; this script never prints them. `.env` points at 127.0.0.1, so container-network
  addresses are overridden with -e (DB_HOST=gis-dev-postgis, S3_ENDPOINT_URL=http://gis-dev-rustfs:9000).

  Actions:
    build     Build image gis-processor:0.1.0 from the current worktree.
    preview   Start a throw-away container on 127.0.0.1:19090 with the same image/env/mount, but with
              WORKER_QUEUES=light so it cannot claim heavy tool jobs while the old Worker is still
              running. Verifies /readyz, Node, Python deps and bind-mount writability, then removes it
              (unless -KeepPreview).
    cutover   Rebuild (unless -NoBuild), remove the old `gis-processor` container and start the new one
              with the toolbox mount. The old running image is tagged gis-processor:0.1.0-v20 for rollback
              unless it already carries a known release tag (v20/v21); the new image is tagged
              gis-processor:0.1.0-v21 after cutover. Confirm with the lead before running this.
    rollback  Recreate the container from the previous release image (default gis-processor:0.1.0-v20,
              the v1.12 20-tool Worker) with the toolbox mount/env so retries of historical jobs keep
              working.
    status    Show container state and probe /healthz + /readyz.

  No data volumes are removed and the host dataDir is only read/used as a bind mount.

.EXAMPLE
  .\scripts\dev_worker_container.ps1 -Action build
  .\scripts\dev_worker_container.ps1 -Action preview
  .\scripts\dev_worker_container.ps1 -Action cutover
#>
[CmdletBinding()]
param(
    [ValidateSet('build', 'preview', 'cutover', 'rollback', 'status')]
    [string]$Action = 'status',

    [string]$Image = 'gis-processor:0.1.0',
    [string]$RollbackImage = 'gis-processor:0.1.0-v20',
    [string]$Name = 'gis-processor',
    [int]$HostPort = 9090,
    [int]$PreviewPort = 19090,
    [string]$Network = 'deploy_default',
    [string]$DbHost = 'gis-dev-postgis',
    [string]$S3Endpoint = 'http://gis-dev-rustfs:9000',
    [string]$DataDir = (Join-Path $PSScriptRoot '..\..\console-server\data\toolbox'),
    [string]$PipIndexUrl = '',
    [switch]$NoBuild,
    [switch]$KeepPreview,
    [int]$ReadyTimeoutSeconds = 120
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$EnvFile = Join-Path $RepoRoot '.env'
$NewReleaseTag = 'gis-processor:0.1.0-v21'  # tag applied to the v1.13 image after a successful cutover

if (-not (Test-Path $EnvFile)) { throw "Missing .env at $EnvFile (it holds DB/S3 secrets; do not commit it)." }
if (-not (Test-Path -LiteralPath $DataDir -PathType Container)) { throw "dataDir not found: $DataDir" }

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

function Invoke-Docker {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$DockerArgs)
    & docker @DockerArgs
    if ($LASTEXITCODE -ne 0) { throw "docker $($DockerArgs -join ' ') failed with exit code $LASTEXITCODE" }
}

function Get-HttpStatus([string]$Url, [int]$TimeoutSeconds = 4) {
    $code = & curl.exe -s -o NUL --max-time $TimeoutSeconds -w '%{http_code}' $Url 2>$null
    if (-not $code) { return '000' }
    return [string]$code
}

function Wait-Ready {
    param([string]$Container, [int]$Port, [int]$TimeoutSeconds)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $url = "http://127.0.0.1:$Port/readyz"
    while ((Get-Date) -lt $deadline) {
        $state = (& docker inspect --format '{{.State.Status}}' $Container 2>$null)
        if ($state -and $state -ne 'running') {
            Write-Host "container $Container is $state" -ForegroundColor Red
            & docker logs --tail 80 $Container 2>&1 | ForEach-Object { Write-Host "  $_" }
            throw "Container $Container exited before becoming ready."
        }
        $code = Get-HttpStatus $url
        if ($code -eq '200') { return $true }
        Start-Sleep -Seconds 2
    }
    Write-Host "Timed out waiting for $url" -ForegroundColor Red
    & docker logs --tail 100 $Container 2>&1 | ForEach-Object { Write-Host "  $_" }
    throw "Container $Container did not become ready within $TimeoutSeconds seconds."
}

function Build-WorkerImage {
    Write-Step "Building $Image from $RepoRoot (Node 24 + toolbox-node + Python deps)"
    $buildArgs = @('build', '-t', $Image)
    if ($PipIndexUrl) { $buildArgs += @('--build-arg', "PIP_INDEX_URL=$PipIndexUrl") }
    $buildArgs += $RepoRoot
    Push-Location $RepoRoot
    try { Invoke-Docker @buildArgs } finally { Pop-Location }
}

# Common container arguments derived from the running container's docker inspect output.
function Get-RuntimeArgs {
    param(
        [string]$ContainerName,
        [int]$Port,
        [string]$RunImage,
        [bool]$WithToolbox,
        [string]$WorkerQueues = 'light,heavy'
    )
    $argsList = @(
        'run', '-d',
        '--name', $ContainerName,
        '--restart', 'unless-stopped',
        '--network', $Network,
        '-p', "127.0.0.1:${Port}:9090",
        '--read-only',
        '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges:true',
        '--tmpfs', '/app/work:size=2g,uid=10001,gid=10001',
        '--tmpfs', '/tmp:size=256m,uid=10001,gid=10001',
        '--env-file', $EnvFile,
        # Override .env loopback addresses with the Docker network names used by the running container.
        '-e', "DB_HOST=$DbHost",
        '-e', 'DB_PORT=5432',
        '-e', 'DB_NAME=gis_console',
        '-e', 'DB_USER=postgres',
        '-e', 'DB_SSLMODE=prefer',
        '-e', 'DB_POOL_MIN_SIZE=1',
        '-e', 'DB_POOL_MAX_SIZE=5',
        '-e', "S3_ENDPOINT_URL=$S3Endpoint",
        '-e', 'S3_REGION=us-east-1',
        '-e', 'S3_PATH_STYLE=true',
        '-e', 'S3_RAW_BUCKET=gis-raw',
        '-e', 'S3_COG_BUCKET=gis-cog',
        '-e', 'S3_TERRAIN_BUCKET=gis-terrain',
        '-e', 'S3_MODELS_BUCKET=gis-models',
        '-e', 'S3_GRAVITY_BUCKET=gis-cog',
        '-e', 'S3_UPLOAD_CONCURRENCY=4',
        '-e', 'QUEUE_BACKEND=postgres',
        '-e', "WORKER_QUEUES=$WorkerQueues",
        '-e', 'WORKER_CONCURRENCY=1',
        '-e', 'PG_POLL_INTERVAL_SECONDS=0.5',
        '-e', 'WORK_DIR=/app/work',
        '-e', 'METRICS_HOST=0.0.0.0',
        '-e', 'METRICS_PORT=9090',
        '-e', 'LOG_LEVEL=INFO',
        '-e', 'SERVICE_NAME=gis-processor',
        '-e', 'GRACEFUL_SHUTDOWN_SECONDS=60',
        '-e', 'MAX_TERRAIN_ZOOM=12',
        '-e', 'MAX_TERRAIN_TILES=1024',
        # Container has GDAL in /usr/bin; clear the Windows GDAL_BIN_DIR from .env.
        '-e', 'GDAL_BIN_DIR='
    )
    if ($WithToolbox) {
        $argsList += @(
            '-v', "${DataDir}:/app/toolbox",
            '-e', 'TOOLBOX_DATA_DIR=/app/toolbox',
            '-e', 'TOOLBOX_NODE_MODULES=/opt/toolbox-node/node_modules'
        )
    }
    $argsList += $RunImage
    return $argsList
}

function Remove-ContainerIfExists([string]$ContainerName) {
    $existing = & docker ps -a --filter "name=^/${ContainerName}$" --format '{{.Names}}'
    if ($existing) {
        Write-Step "Removing existing container $ContainerName"
        Invoke-Docker rm -f $ContainerName | Out-Null
    }
}

function Test-ContainerToolchain([string]$ContainerName) {
    Write-Step 'Verifying Node 24, toolbox node_modules and Python deps inside the container'
    & docker exec $ContainerName node --version
    if ($LASTEXITCODE -ne 0) { throw 'node is not available in the container' }
    & docker exec $ContainerName sh -c 'test -d /opt/toolbox-node/node_modules/3d-tiles-tools && test -d /opt/toolbox-node/node_modules/@haot/osgb-converter && echo toolbox-node_modules=ok'
    if ($LASTEXITCODE -ne 0) { throw 'toolbox-node dependencies are missing in the container' }
    & docker exec $ContainerName sh -c 'test -f /opt/toolbox-node/node_modules/3d-tiles-tools/build/src/cli.mjs && test -f /opt/toolbox-node/osgb_convert.mjs && test -f /opt/toolbox-node/tiles_tools.mjs && node --check /opt/toolbox-node/osgb_convert.mjs && node --check /opt/toolbox-node/tiles_tools.mjs && echo toolbox-wrappers=ok'
    if ($LASTEXITCODE -ne 0) { throw 'toolbox Node wrappers or 3d-tiles-tools CLI are missing/invalid in the container' }
    & docker exec $ContainerName python -c "import laspy, pyproj, PIL; print('python-deps=ok', 'laspy', laspy.__version__, 'PIL', PIL.__version__)"
    if ($LASTEXITCODE -ne 0) { throw 'required Python deps (laspy/pyproj/Pillow) are missing in the container' }
    & docker exec $ContainerName python -c "from gis_processor.handlers import build_default_registry as b; from gis_processor.handlers.toolbox_core import TOOLBOX_ACTIVE_JOB_TYPES as a, TOOLBOX_LEGACY_JOB_TYPES as l, TOOLBOX_JOB_TYPES as t; r=set(b().job_types()); assert len(a) == 17 and len(l) == 6 and len(t) == 23 and len(r) == 41 and set(t) <= r, (len(a), len(l), len(t), len(r), sorted(set(t)-r)); print('toolbox-handlers=ok', len(a), 'active', len(l), 'legacy', len(t), 'total toolbox')"
    if ($LASTEXITCODE -ne 0) { throw 'toolbox handlers are missing in the container (expected 17 active + 6 legacy = 23 toolbox handlers, 41 total operators)' }
    Write-Step 'Checking bind mount visibility/writability as UID 10001'
    & docker exec $ContainerName sh -c 'ls -ld /app/toolbox && ls /app/toolbox && touch /app/toolbox/.e2e-mount-probe && rm -f /app/toolbox/.e2e-mount-probe && echo bind_mount=rw'
    if ($LASTEXITCODE -ne 0) { throw 'bind mount /app/toolbox is not writable by UID 10001' }
}

switch ($Action) {
    'build' {
        Build-WorkerImage
        Write-Step "Built $Image. Running container still uses its previous image until cutover."
    }

    'preview' {
        if (-not $NoBuild) { Build-WorkerImage }
        $previewName = 'gis-processor-preview'
        Remove-ContainerIfExists $previewName
        # WORKER_QUEUES=light: the preview must not claim heavy toolbox jobs while the old Worker runs.
        $runArgs = Get-RuntimeArgs -ContainerName $previewName -Port $PreviewPort -RunImage $Image -WithToolbox $true -WorkerQueues 'light'
        Write-Step "Starting preview container $previewName on 127.0.0.1:$PreviewPort (WORKER_QUEUES=light, mounted $DataDir)"
        Invoke-Docker @runArgs | Out-Null
        try {
            Wait-Ready -Container $previewName -Port $PreviewPort -TimeoutSeconds $ReadyTimeoutSeconds
            Write-Step "preview /healthz: $(& curl.exe -s http://127.0.0.1:$PreviewPort/healthz)"
            Write-Step "preview /readyz : $(& curl.exe -s http://127.0.0.1:$PreviewPort/readyz)"
            & docker logs --tail 25 $previewName 2>&1 | ForEach-Object { Write-Host "  $_" }
            Test-ContainerToolchain $previewName
            Write-Step 'PREVIEW OK'
        }
        finally {
            if (-not $KeepPreview) {
                Write-Step "Removing preview container $previewName"
                & docker rm -f $previewName | Out-Null
            }
            else {
                Write-Host "Preview container kept running on 127.0.0.1:$PreviewPort (name $previewName). Remove with: docker rm -f $previewName"
            }
        }
    }

    'cutover' {
        if (-not $NoBuild) { Build-WorkerImage }
        $old = & docker ps -a --filter "name=^/${Name}$" --format '{{.Names}}'
        if ($old) {
            $oldImageId = & docker inspect --format '{{.Image}}' $Name 2>$null
            $newImageId = & docker image inspect $Image --format '{{.Id}}' 2>$null
            $oldTags = & docker image inspect $oldImageId --format '{{json .RepoTags}}' 2>$null
            # Keep the rollback tag pointing at the previous release image. The running image may
            # already be tagged as the rollback image (v20) or as the current release (v21, e.g. a
            # repeated cutover); do not overwrite the rollback tag with a newer Worker image.
            $oldIsKnownV20 = $oldTags -and (($oldTags | ConvertFrom-Json) -contains $RollbackImage)
            $oldIsKnownV21 = $oldTags -and (($oldTags | ConvertFrom-Json) -contains $NewReleaseTag)
            if ($oldImageId -and $oldImageId -ne $newImageId -and -not ($oldIsKnownV20 -or $oldIsKnownV21)) {
                Write-Step "Tagging running container image $oldImageId as $RollbackImage"
                Invoke-Docker tag $oldImageId $RollbackImage | Out-Null
            }
            Write-Step "Stopping and removing old container $Name"
            Invoke-Docker rm -f $Name | Out-Null
        }
        $runArgs = Get-RuntimeArgs -ContainerName $Name -Port $HostPort -RunImage $Image -WithToolbox $true
        Write-Step "Starting $Name from $Image on 127.0.0.1:$HostPort with $DataDir -> /app/toolbox"
        Invoke-Docker @runArgs | Out-Null
        Wait-Ready -Container $Name -Port $HostPort -TimeoutSeconds $ReadyTimeoutSeconds
        Write-Step "new /readyz : $(& curl.exe -s http://127.0.0.1:$HostPort/readyz)"
        & docker logs --tail 30 $Name 2>&1 | ForEach-Object { Write-Host "  $_" }
        Test-ContainerToolchain $Name
        Invoke-Docker tag $Image $NewReleaseTag | Out-Null
        Write-Step "Tagged new image as $NewReleaseTag"
        Write-Step "CUTOVER OK. Rollback: .\scripts\dev_worker_container.ps1 -Action rollback"
    }

    'rollback' {
        $fallback = & docker image inspect $RollbackImage --format '{{.Id}}' 2>$null
        if (-not $fallback) { throw "Rollback image $RollbackImage not found. Cutover from the v1.12 Worker tags the previous image automatically; otherwise tag a previous release image as $RollbackImage" }
        Remove-ContainerIfExists $Name
        $runArgs = Get-RuntimeArgs -ContainerName $Name -Port $HostPort -RunImage $RollbackImage -WithToolbox $true
        Write-Step "Starting $Name from $RollbackImage (previous v1.12 20-tool Worker with toolbox mount)"
        Invoke-Docker @runArgs | Out-Null
        Wait-Ready -Container $Name -Port $HostPort -TimeoutSeconds $ReadyTimeoutSeconds
        Write-Step "ROLLBACK OK: $(& curl.exe -s http://127.0.0.1:$HostPort/readyz)"
    }

    'status' {
        & docker ps -a --filter "name=^/${Name}$" --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
        $running = & docker inspect --format '{{.State.Running}}' $Name 2>$null
        if ($running -eq 'true') {
            Write-Host "healthz: $(& curl.exe -s http://127.0.0.1:$HostPort/healthz)"
            Write-Host "readyz : $(& curl.exe -s http://127.0.0.1:$HostPort/readyz)"
            Write-Host 'mounts :'
            & docker inspect --format '{{range .Mounts}}  {{.Type}} {{.Source}} -> {{.Destination}} rw={{.RW}}{{println}}{{end}}' $Name
            Write-Host 'toolbox env:'
            & docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' $Name | Select-String -Pattern '^TOOLBOX_|^WORKER_QUEUES=|^QUEUE_BACKEND='
        }
        else {
            Write-Host "container $Name is not running." -ForegroundColor Yellow
        }
    }
}
