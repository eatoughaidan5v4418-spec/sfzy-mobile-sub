$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

python -m sfzy_mobile update --output public --state state/state.json @args
if ($LASTEXITCODE -ne 0) {
    throw "Subscription update failed with exit code $LASTEXITCODE"
}

