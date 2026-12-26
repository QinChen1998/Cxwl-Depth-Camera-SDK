param([switch]$Check)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$product = Get-Content -LiteralPath (Join-Path $project 'sdk/product.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($product.sdk_version -notmatch '^(\d+)\.(\d+)\.(\d+)$') { throw 'Invalid SDK semantic version.' }
$major, $minor, $patch = $Matches[1], $Matches[2], $Matches[3]
$text = @"
/** @file DepthSdkVersion.h
 * @brief 版本与 ABI 宏。由 sdk/product.json 生成。
 */
#ifndef CXWL_DEPTH_SDK_VERSION_H
#define CXWL_DEPTH_SDK_VERSION_H
/** SDK 语义版本字符串。 */
#define CXWL_DEPTH_VERSION "$($product.sdk_version)"
/** SDK 主版本号。 */
#define CXWL_DEPTH_VERSION_MAJOR $major
/** SDK 次版本号。 */
#define CXWL_DEPTH_VERSION_MINOR $minor
/** SDK 修订版本号。 */
#define CXWL_DEPTH_VERSION_PATCH $patch
/** 当前 C 接口的 ABI 版本。首次创建句柄前与 CxwlDepth_AbiVersion() 比较。 */
#define CXWL_DEPTH_ABI_VERSION $($product.abi_version)u
#define CXWL_DEPTH_FILE_VERSION $major,$minor,$patch,0
#define CXWL_DEPTH_FILE_VERSION_STRING "$($product.sdk_version).0"
#define CXWL_DEPTH_PRODUCT_NAME "$($product.product)"
#define CXWL_DEPTH_RELEASE_DATE "$($product.release_date)"
#define CXWL_DEPTH_COPYRIGHT "Copyright (C) 2026 RGBD Depth Camera SDK authors"
#endif
"@ + "`n"
$path = Join-Path $project 'sdk/DepthSdkVersion.h'
$current = if (Test-Path -LiteralPath $path) { [IO.File]::ReadAllText($path) } else { '' }
if ($current -cne $text) {
    if ($Check) { throw 'Regenerate sdk/DepthSdkVersion.h from sdk/product.json.' }
    [IO.File]::WriteAllText($path, $text, [Text.UTF8Encoding]::new($false))
}

# Keep the installable clients and the wheel shown in the manual on the SDK release.
# Do not rewrite their minimum compiler, Python, ROS or ABI requirements.
function Sync-SdkClientVersion([string]$RelativePath, [string]$Pattern) {
    $file = Join-Path $project $RelativePath
    $original = [IO.File]::ReadAllText($file)
    $fields = [regex]::Matches($original, $Pattern)
    if ($fields.Count -ne 1) { throw "Expected one package version in $RelativePath." }
    $field = $fields[0].Groups['version']
    if ($field.Value -ceq $product.sdk_version) { return }
    if ($Check) { throw "Regenerate $RelativePath from sdk/product.json." }
    $updated = $original.Remove($field.Index, $field.Length).Insert($field.Index, $product.sdk_version)
    [IO.File]::WriteAllText($file, $updated, [Text.UTF8Encoding]::new($false))
}

$number = '(?<version>\d+\.\d+\.\d+)'
Sync-SdkClientVersion 'sdk/bindings/python/pyproject.toml' ('(?m)^version = "' + $number + '"')
Sync-SdkClientVersion 'sdk/bindings/ros2/cxwl_depth_camera/package.xml' ('<version>' + $number + '</version>')
foreach ($client in @('Cxwl.Depth', 'Capture')) {
    Sync-SdkClientVersion "sdk/bindings/csharp/$client/$client.csproj" ('<Version>' + $number + '</Version>')
}
Sync-SdkClientVersion 'docs/sdk/integrations.md' ('cxwl_depth-' + $number + '-py3-none-any\.whl')
Sync-SdkClientVersion 'tools/sdk_package/integration/conan/conanfile.py' ('(?m)^    version = "' + $number + '"')
Sync-SdkClientVersion 'tools/sdk_package/integration/vcpkg/ports/cxwl-depth-sdk/vcpkg.json' ('"version": "' + $number + '"')
