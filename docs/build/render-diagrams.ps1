# Regenerates images/diag_miss.png, diag_hit.png, diag_down.png from diagrams.js
# using Microsoft Edge in headless mode. Run from anywhere: .\render-diagrams.ps1
$here = $PSScriptRoot
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$html = Join-Path $here "diagrams"
$profileDir = Join-Path $env:TEMP "ex2-diagrams-edge"

$sizes = node (Join-Path $here "diagrams.js") $html
foreach ($line in $sizes) {
    $name, $w, $h = $line -split ' '
    $src = "file:///" + ((Join-Path $html "$name.html") -replace '\\', '/')
    & $edge --headless=new --disable-gpu --hide-scrollbars --user-data-dir="$profileDir" `
        --force-device-scale-factor=2 --window-size="$w,$h" `
        --screenshot="$(Join-Path $here "images\$name.png")" $src | Out-Null
}
Get-ChildItem (Join-Path $here "images\diag_*.png") | Select-Object Name, Length
