param([Parameter(Mandatory)][string]$Serial,[Parameter(Mandatory)][string]$BoardDir,[string[]]$Rounds=@('view','second','third'),[ValidateRange(1,400000)][int]$Frames=5120,[string]$Output='results',
 [ValidateSet('15','30')][string]$Hz='15',[ValidateSet('standard','high','long-range','dual','long-range-dual')][string]$Accuracy='standard',
 [ValidateSet('auto','8x8','16x16','32x32','48x32')][string]$Resolution='auto',
 [ValidateSet('on','off')][string]$Signal='on',
 [ValidateSet('phase','int','off')][string]$Sync='phase',[ValidateSet('i2c','off')][string]$Imu='i2c',
 [ValidateSet('saved','verify')][string]$IQ='saved',[switch]$Functional,[switch]$Period34,
 [switch]$H265,[switch]$SaveVideo)
$ErrorActionPreference='Stop'
$Resolution=$Resolution.ToLowerInvariant()
$Accuracy=$Accuracy.ToLowerInvariant()
$Signal=$Signal.ToLowerInvariant()
if($Resolution -eq 'auto'){$Resolution=if($Hz -eq '15'){'48x32'}else{'16x16'}}
if($Accuracy -like 'long-range*' -and $Resolution -ne '8x8'){throw 'Only 8x8 supports long-range presets'}
if($BoardDir -notmatch '^/[A-Za-z0-9_./-]+$' -or $Serial -notmatch '^[a-zA-Z0-9_-]+$') { throw 'bad device path' }
$exe=(Resolve-Path "$PSScriptRoot/tri_test.exe").Path
$audit=(Resolve-Path "$PSScriptRoot/audit.exe").Path
if($SaveVideo -and !$H265){throw 'Use -SaveVideo only with -H265'}
if($H265 -and $Hz -ne '15'){throw 'H265 requires the 15 Hz profile'}
if($H265){$hevc=(Resolve-Path "$PSScriptRoot/h265_check.exe").Path}
$failed=0
$period=if($Period34){34}elseif($Hz -eq '30'){33}else{66}
if($Period34 -and ($Hz -ne '30' -or !$Functional)){throw 'Use -Period34 only with -Hz 30 -Functional'}
if(!$Functional -and ($Sync -ne 'phase' -or $Imu -ne 'i2c' -or $Frames -lt 300*[int]$Hz)){
 throw 'Use -Functional for short tests, preview and IMU-off tests.'
}
$board=((adb -s $Serial shell 'grep Serial /proc/cpuinfo') -join '').Trim()
if($board -notmatch ([regex]::Escape($Serial)+'$')){ throw "Board ID mismatch $board" }
foreach($name in $Rounds){
 if($name -notmatch '^[a-zA-Z0-9_-]+$'){throw 'Invalid run name'}
 $dir=(New-Item -ItemType Directory -Path "$Output/$name").FullName
 $port=((adb -s $Serial forward tcp:0 tcp:18862) -join '').Trim()
 if($port -notmatch '^[0-9]+$'){throw 'no port'}
 $videoPort=$null
 $client=$null
 $video=$null
 try{
    if($H265){
        $videoPort=((adb -s $Serial forward tcp:0 tcp:8840) -join '').Trim()
        if($videoPort -notmatch '^[0-9]+$'){throw 'no H265 port'}
        $videoArgs="$videoPort $Frames"
        if($SaveVideo){$videoArgs+=' --save'}
        $video=Start-Process -WindowStyle Hidden -FilePath $hevc -ArgumentList $videoArgs -WorkingDirectory $dir -PassThru -RedirectStandardOutput "$dir/h265.log" -RedirectStandardError "$dir/h265.err"
    }
    $mode=if($name -like 'view*'){'show'}else{'headless'}
    $visibility=if($mode -eq 'show'){'Normal'}else{'Hidden'}
    $client=Start-Process -WindowStyle $visibility -FilePath $exe -ArgumentList "$port $Frames $mode" -WorkingDirectory $dir -PassThru -RedirectStandardOutput "$dir/monitor.log" -RedirectStandardError "$dir/client.err"
    $cmd="cd $BoardDir && sh run.sh --take-camera --frames $Frames --tof-hz $Hz --tof-period-ms $period --tof-accuracy $Accuracy --imu $Imu --sync-mode $Sync --rgb-startup $IQ"
    $cmd+=" --tof-resolution $Resolution --tof-signal $Signal"
    if($H265){$cmd+=' --h265'}
    # Older ADB shell transports may report host exit code 0 even when run.sh failed.
    $cmd+='; rc=$?; echo TRI_RUN_RC=$rc; exit $rc'
    adb -s $Serial shell $cmd 2>&1 | Out-File "$dir/board.log" -Encoding utf8
    $code=$LASTEXITCODE
    $marker=@(Select-String -Path "$dir/board.log" -Pattern '^TRI_RUN_RC=([0-9]+)\s*$')
    if($code -ne 0 -or $marker.Count -ne 1 -or $marker[0].Matches[0].Groups[1].Value -ne '0'){
        Get-Content "$dir/board.log" -Tail 30
        throw "Board acquisition incomplete or failed (ADB=$code). See $dir/board.log"
    }
    if(!$client.WaitForExit(95000)){throw 'client timeout'}
    Get-Content "$dir/monitor.log" -Tail 4
    Get-Content "$dir/board.log" |Select-String 'SUMMARY|IMU ERROR|IMU RESTORED|TRI_STOPPED|restore error'| ForEach-Object {$_.Line}
    if($client.ExitCode -eq 2){Get-Content "$dir/client.err";throw "TRI1 receiver failed"}
    if($Imu -eq 'i2c' -and !(Select-String -Quiet -Path "$dir/board.log" -Pattern 'IMU RESTORED')){throw 'IMU restoration not confirmed'}
    if(Select-String -Quiet -Path "$dir/board.log" -Pattern 'restore error|IMU WARNING|exit error'){throw 'Review restoration errors'}
    if(!(Select-String -Quiet -Path "$dir/monitor.log" -Pattern "^profile=--tof-hz $Hz --tof-accuracy $Accuracy --sync-mode $Sync --imu $Imu --tof-period-ms $period ")){throw 'Wire profile mismatch'}
    if(!(Select-String -Quiet -Path "$dir/monitor.log" -Pattern "^profile=.* --tof-resolution $Resolution --tof-signal $Signal\s*$")){throw 'Wire resolution/signal mismatch'}
    $readback=Get-Content "$dir/board.log" | Where-Object {$_ -match '^\{"verified":'} | ConvertFrom-Json
    $format=if($Signal -eq 'on'){9}else{1}
    $dual=if($Accuracy -eq 'long-range-dual'){2}elseif($Accuracy -eq 'dual'){1}else{0}
    if(!$readback.verified -or $readback.result_format -ne $format -or $readback.dual_mode -ne $dual -or $readback.period_ms -ne $period){throw 'ToF readback mismatch'}
    $signalRe=if($Signal -eq 'on'){'[1-9][0-9]*'}else{'0'}
    if(!(Select-String -Quiet -Path "$dir/board.log" -Pattern "^PROFILE_STATS .* invalid=0 .*signal_sum=$signalRe\s*$")){throw 'Invalid ToF dimensions, payload or signal'}
    if(!$Functional -and !(Select-String -Quiet -Path "$dir/monitor.log" -Pattern "^previews=0 valid_depth=[1-9][0-9]* signal_sum=$signalRe\s*$")){throw 'No valid synchronized depth or signal data'}
    if(!(Select-String -Quiet -Path "$dir/board.log" -Pattern '^TRI_STOPPED')){throw 'Board cleanup missing'}
    if($IQ -eq 'verify' -and !(Select-String -Quiet -Path "$dir/board.log" -Pattern '^IQ_(VERIFIED|FALLBACK) ')){throw 'Missing IQ decision'}
    if($H265){
        if(!$video.WaitForExit(10000)){throw 'H265 timeout'}
        Get-Content "$dir/h265.log" -Tail 1
        Get-Content "$dir/h265.err"
        Push-Location $dir
        try {
            & $hevc --audit | Tee-Object -FilePath "$dir/h265_audit.log"
            $videoAudit=$LASTEXITCODE
        } finally {Pop-Location}
        if($video.ExitCode -eq 3 -and $videoAudit -eq 0){
            Write-Warning 'Camera ID gap in startup only, confirmed by TRI1. See h265_audit.log.'
        }
        if($video.ExitCode -notin 0,3 -or $videoAudit -ne 0 -or
           !(Select-String -Quiet -Path "$dir/board.log" -Pattern "^H265_STATS submitted=$Frames rejected=0 encoded=$Frames sent=$Frames failed=0")){
            $failed++
            Write-Warning "H265 completeness or PTS check failed in $dir"
        }
    }
    if($Functional){
        if(!(Select-String -Quiet -Path "$dir/board.log" -Pattern "^SUMMARY frames=$Frames .* imu_errors=0 drops=0") -or
           (Get-Content "$dir/triplets.csv" | Measure-Object -Line).Lines -ne ($Frames+1) -or
           ((Get-Item "$dir/imu.bin").Length -gt 0) -ne ($Imu -eq 'i2c')){
           throw 'Check data, logs and frame count'
        }
        if($Sync -eq 'phase' -and [int]$Frames -ge 30*[int]$Hz -and
           !(Select-String -Quiet -Path "$dir/monitor.log" -Pattern "^previews=0 valid_depth=[1-9][0-9]* signal_sum=$signalRe\s*$")){
           throw 'No synchronized depth frames. Inspect diagnostics and clock drift.'
        }
        Write-Output 'FUNCTION_ONLY: inspect gaps and sync separately'
        continue
    }
    & $audit $dir | Tee-Object -FilePath "$dir/audit.log"
    if($LASTEXITCODE -ne 0 -or $client.ExitCode -ne 0 -or
       !(Select-String -Quiet -Path "$dir/monitor.log" -Pattern '^RESULT=PASS') -or
       !(Select-String -Quiet -Path "$dir/board.log" -Pattern "^SUMMARY frames=$Frames .* rejected=0 .* imu_errors=0 drops=0")){
        $failed++
    }
 }finally{
    foreach($child in @($video,$client)){
        if($child -and !$child.HasExited){$child.Kill(); $child.WaitForExit()}
    }
    if($videoPort -match '^[0-9]+$'){adb -s $Serial forward --remove "tcp:$videoPort"}
    adb -s $Serial forward --remove "tcp:$port"
 }
}
if($failed){throw "$failed run(s) failed acceptance. See $Output"}
