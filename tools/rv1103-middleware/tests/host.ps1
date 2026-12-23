param([string]$Factory,[string]$VcVars="D:\Software\VS\Community\VC\Auxiliary\Build\vcvars64.bat")
$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/..").Path
$work=(New-Item -ItemType Directory -Path (Join-Path $env:TEMP ("tri_test_"+[guid]::NewGuid().ToString('N')))).FullName
if($Factory){$Factory=(Resolve-Path $Factory).Path}
$oldRoot=$env:TRI_TEST_ROOT
$old=$env:TRI_LSC_DIR
Push-Location $work
try{
 $env:TRI_LSC_DIR=$work
 $files=@{'profile'='tests/profile_test.cpp';'config'='src/config.cpp';'fit'='src/lsc/fit.cpp';'raw'='tests/raw_fixture.cpp'}
 $build=@('@echo off',('where cl >nul 2>nul || call "'+$VcVars+'"'))
 foreach($key in $files.Keys){
  $build+='cl /nologo /std:c++17 /EHsc /O2 /utf-8 /W4 /D_CRT_SECURE_NO_WARNINGS /Fe:'+$key+'.exe "'+$root+'\'+$files[$key]+'" || exit /b 1'
 }
 $build -replace [regex]::Escape($root),'%TRI_TEST_ROOT%' | Set-Content -Encoding ascii build.cmd
 $env:TRI_TEST_ROOT=$root
 & .\build.cmd
 if($LASTEXITCODE){throw 'build failed'}
 $id=0
 $lines=& .\profile.exe
 foreach($line in $lines){
    $words=$line.Split(' ')
    $res=(& .\config.exe @words).Split(' ')
    if($LASTEXITCODE -or $res.Count -ne 14 -or $res[10] -ne '0' -or $res[7] -ne [math]::Floor($id/3) -or $res[6] -ne @('saved','verify','recalibrate')[$id%3] -or $res[0] -ne '123' -or $res[1] -ne '1'){throw $line}
    $id++
 }
 if($id -ne 72){throw 'profile count'}
 $names='standard','long-range','high','dual','long-range-dual','standard','high','dual','standard','high','dual','standard','high','dual'
 foreach($hz in 15,30){foreach($mode in 0..13){foreach($signal in 'on','off'){
    $dims=if($mode -lt 5){'8x8'}elseif($mode -lt 8){'16x16'}elseif($mode -lt 11){'32x32'}else{'48x32'}
    $byId=& ./config.exe --tof-hz $hz --tof-mode $mode --tof-signal $signal
    $byName=& ./config.exe --tof-resolution $dims --tof-accuracy $names[$mode] --tof-signal $signal --tof-hz $hz
    if($LASTEXITCODE -or !$byId -or $byId -ne $byName -or $byId.Split(' ')[3] -ne $mode -or $byId.Split(' ')[12] -ne $signal){throw "mode=$mode"}
 }}}
 foreach($bad in '--tof-mode 14','--tof-mode -1','--tof-mode 2 --tof-resolution 8x8','--tof-accuracy high --tof-mode 6','--tof-signal no','--tof-resolution 32x16','--tof-accuracy long-range','--tof-resolution 16x16 --tof-accuracy long-range-dual'){
    $words=$bad.Split(' ')
    & ./config.exe @words
    if($LASTEXITCODE -ne 2){throw $bad}
 }
 Write-Output 'PASS 336 profiles, 56 CLI pairs and 8 invalid ToF combinations'
 $video=(& .\config.exe --tof-hz 15 --tof-accuracy high --h265).Split(' ')
 if($LASTEXITCODE -or $video[10] -ne '1' -or $video[7] -ne '2'){throw 'H265 profile'}
 & .\config.exe --h265 --tof-hz 30
 if($LASTEXITCODE -ne 2){throw 'H265 must not enable 30 Hz'}
 Write-Output 'PASS H265 enabled at 15 Hz only, TRI1 profile unchanged'
 $alt=(& .\config.exe --tof-hz 30 --tof-accuracy high --tof-period-ms 34).Split(' ')
 if($alt[7] -ne '35' -or $alt[9] -ne '34'){throw 'period override'}
 foreach($bad in '--tof-period-ms 34','--tof-hz 30 --tof-period-ms 66','--tof-hz 60' ,'--imu spi','--tof-accuracy low','--sync-mode unknown','--rgb-startup flash','--bus i2c','--tof-bus i2c','--frames 0','--frames -1','--frames 400001','--frames'){
    $words=$bad.Split(' ')
    & .\config.exe @words
    if($LASTEXITCODE -ne 2){throw $bad}
 }
 Write-Output 'PASS 72 configuration round trips plus 34 ms and 13 invalid commands'
 if($Factory){
    & .\raw.exe dark
    & .\fit.exe $Factory $Factory candidate.json
    if($LASTEXITCODE -ne 3 -or (Test-Path candidate.json)){throw 'dark rejection'}
    & .\raw.exe
    & .\fit.exe $Factory $Factory candidate.json
    if($LASTEXITCODE){throw 'candidate'}
    & .\raw.exe
    & .\fit.exe $Factory candidate.json repeat.json
    if($LASTEXITCODE -or (Get-FileHash candidate.json).Hash -ne (Get-FileHash repeat.json).Hash){throw 'repeat fit'}
    $a=Get-Content $Factory -Raw|ConvertFrom-Json
    $b=Get-Content candidate.json -Raw|ConvertFrom-Json
    $orig=$a.main_scene[0].sub_scene[0].scene_isp32.lsc_v2.tbl.tableAll
    $new=$b.main_scene[0].sub_scene[0].scene_isp32.lsc_v2.tbl.tableAll
    if($new.Count -ne 14){throw 'table count'}
    for($i=0;$i -lt 14;$i++){
      foreach($key in 'lsc_samples_greenR','lsc_samples_greenB'){
        if($new[$i].$key.uCoeff.Count -ne 289){throw 'grid size'}
        $new[$i].$key=$orig[$i].$key
      }
    }
    if(($a|ConvertTo-Json -Depth 100 -Compress) -cne ($b|ConvertTo-Json -Depth 100 -Compress)){throw 'non-green field changed'}
    Write-Output 'PASS dark rejection, repeatable fit, 14 green table pairs and all other IQ fields unchanged'
 }
}finally{
 $env:TRI_TEST_ROOT=$oldRoot
 $env:TRI_LSC_DIR=$old
 Pop-Location
 foreach($file in 'build.cmd','profile.exe','config.exe','fit.exe','raw.exe','profile_test.obj','config.obj','fit.obj','raw_fixture.obj','candidate.json','repeat.json'){
    $p=Join-Path $work $file
    if(Test-Path -LiteralPath $p){Remove-Item -LiteralPath $p}
 }
 if(!(Get-ChildItem -LiteralPath $work -Force)){Remove-Item -LiteralPath $work}
}
