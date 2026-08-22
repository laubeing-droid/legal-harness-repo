$ErrorActionPreference = 'SilentlyContinue'
$root = (Get-Location).Path
$items = Get-ChildItem -Recurse -Force -Path $root | Where-Object { $_.Attributes -band [System.IO.FileAttributes]::ReparsePoint }
if ($items.Count -eq 0) {
    [pscustomobject]@{ Count = 0; Items = @() } | ConvertTo-Json -Depth 4
} else {
    $items | Select-Object FullName, Attributes, LinkType | ConvertTo-Json -Depth 4
}