# Pin both official archives to one llama.cpp build. Only use the Vulkan plugin from the second archive.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root "runtime"
$download = Join-Path $root "downloads"
$zip = Join-Path $download "llama.zip"
$source = Join-Path $download "llama"
$expected = "ec98487e762d7dd4fb11cabc4a25e419eeaf55eb2faa5fc39107c08b28e789f4"
$url = "https://github.com/ggml-org/llama.cpp/releases/download/b13724/llama-b13724-bin-win-cpu-x64.zip"
New-Item -ItemType Directory -Force -Path $target,$download | Out-Null
if (-not (Test-Path -LiteralPath $zip)) {
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
}
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) {
    throw "Unexpected llama.cpp checksum"
}
Expand-Archive -LiteralPath $zip -DestinationPath $source -Force
Get-ChildItem -LiteralPath $source -File -Recurse | Where-Object {
    $_.Name -match '^(ggml.*|libomp|mtmd|llama|llama-common|llama-server-impl)\.dll$|^llama-server\.exe$|^LICENSE'
} | Copy-Item -Destination $target

# Keep the optional module out of the CPU loader's normal search path.
$vkZip = Join-Path $download "llama-b13724-bin-win-vulkan-x64.zip"
if (-not (Test-Path -LiteralPath $vkZip)) {
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/ggml-org/llama.cpp/releases/download/b13724/llama-b13724-bin-win-vulkan-x64.zip" -OutFile $vkZip
}
if ((Get-FileHash -LiteralPath $vkZip -Algorithm SHA256).Hash -ne "a8bd62269e5222ba75a9434fb13342a61cf1284d32d881d4b833e17c2deab801") {
    throw "Unexpected llama.cpp Vulkan checksum"
}
$plugin = Join-Path $target "vulkan"
New-Item -ItemType Directory -Force -Path $plugin | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead($vkZip)
try {
    $module = $archive.GetEntry("ggml-vulkan.dll")
    if ($null -eq $module) { throw "Missing ggml-vulkan.dll" }
    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($module, (Join-Path $plugin "ggml-vulkan.dll"), $true)
} finally { $archive.Dispose() }
$license = Join-Path $target "LICENSE-llama.cpp"
if (-not (Test-Path -LiteralPath $license)) {
    Invoke-WebRequest -UseBasicParsing -Uri "https://raw.githubusercontent.com/ggml-org/llama.cpp/b13724/LICENSE" -OutFile $license
}
if ((Get-FileHash -LiteralPath $license -Algorithm SHA256).Hash -ne "94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d") {
    throw "Unexpected llama.cpp license checksum"
}
