[CmdletBinding()]
param(
    [string] $ArtifactRoot = (Join-Path $PWD '.artifacts/linux-image'),
    [switch] $AuditOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repositoryRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
$artifactsPath = Join-Path $repositoryRoot '.artifacts'
$destination = [IO.Path]::GetFullPath($ArtifactRoot)
$comparison = if ($IsWindows) { [StringComparison]::OrdinalIgnoreCase } else { [StringComparison]::Ordinal }
if (-not $destination.StartsWith($artifactsPath + [IO.Path]::DirectorySeparatorChar, $comparison)) {
    throw 'The Linux image context must be under the repository .artifacts directory.'
}
if (Test-Path -LiteralPath $destination) { throw 'Use an empty Linux image context for this source revision.' }

$project = Join-Path $repositoryRoot 'Sollatek.DataSync/Sollatek.DataSync.csproj'
$config = Join-Path $repositoryRoot 'NuGet.Config'
$properties = @(
    '-p:Configuration=Release', '-p:SelfContained=false', '-p:UseAppHost=false',
    '-p:DataSyncProvider=all', '-p:DataSyncMonitoringProvider=none'
)
dotnet restore $project --configfile $config --locked-mode @properties `
    '-p:NuGetAudit=true' '-p:NuGetAuditMode=all' '-p:NuGetAuditLevel=low' `
    '-p:WarningsAsErrors=NU1900%3BNU1901%3BNU1902%3BNU1903%3BNU1904%3BNU1905'
if ($LASTEXITCODE -ne 0) { throw 'The locked DataSync NuGet audit failed.' }

$runtimes = [ordered]@{ amd64 = 'linux-x64'; arm64 = 'linux-arm64' }
$assetsPath = Join-Path (Split-Path -Parent $project) 'obj/project.assets.json'
$targets = (Get-Content -LiteralPath $assetsPath -Raw | ConvertFrom-Json -AsHashtable).targets
foreach ($runtime in $runtimes.Values) {
    if (-not $targets.ContainsKey("net10.0/$runtime")) { throw "The audited graph is missing $runtime." }
}
if ($AuditOnly) { return }

foreach ($arch in $runtimes.Keys) {
    $runtime = $runtimes[$arch]
    $payload = Join-Path $destination $arch
    dotnet publish $project --runtime $runtime --no-restore --no-self-contained `
        --disable-build-servers -m:1 --output $payload @properties -p:DebugType=None -p:DebugSymbols=false
    if ($LASTEXITCODE -ne 0) { throw "DataSync publish failed for $runtime." }

    $windowsNative = @(Get-ChildItem -LiteralPath $payload -Recurse -File |
        Where-Object { $_.Name -like 'Microsoft.Data.SqlClient.SNI*' })
    if ($windowsNative.Count -ne 0) { throw "Windows native SQL networking files were found in the $runtime image payload." }
    if (-not (Test-Path -LiteralPath (Join-Path $payload 'Sollatek.DataSync.dll') -PathType Leaf)) {
        throw "The $runtime image payload is missing the DataSync executable assembly."
    }

    $developmentSettings = Join-Path $payload 'appsettings.Development.json'
    if (Test-Path -LiteralPath $developmentSettings -PathType Leaf) { Remove-Item -LiteralPath $developmentSettings }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'appsettings.public.json') -Destination (Join-Path $payload 'appsettings.json') -Force
    Copy-Item -LiteralPath (Join-Path $repositoryRoot 'LICENCE.md') -Destination $payload
}
