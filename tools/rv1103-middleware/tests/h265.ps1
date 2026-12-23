param([string]$Receiver = (Join-Path $PSScriptRoot '../example/h265_check.exe'))
$ErrorActionPreference='Stop'
$exe=(Resolve-Path $Receiver).Path
$base=Join-Path $env:TEMP ('tri_hevc_'+[guid]::NewGuid().ToString('N'))
$paths=@('valid','short','oversized','gap','shifted','duplicate')
try {
    foreach($case in $paths) {
        $dir=(New-Item -ItemType Directory -Path (Join-Path $base $case)).FullName
        $socket=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
        $socket.Start()
        $child=$null
        try {
            $port=$socket.LocalEndpoint.Port
            $child=Start-Process -WindowStyle Hidden -FilePath $exe -ArgumentList "$port 2" -PassThru -WorkingDirectory $dir -RedirectStandardOutput "$dir/out.txt" -RedirectStandardError "$dir/err.txt"
            $accept=$socket.AcceptTcpClientAsync()
            if(!$accept.Wait(5000)){throw "No connection ($case)"}
            $client=$accept.Result
            $stream=$client.GetStream()
            $writer=[IO.BinaryWriter]::new($stream)
            for($i=0;$i -lt 2;$i++){
                $n=6
                if($case -eq 'oversized' -and !$i){$n=2000000}
                $writer.Write([uint32]0x35363248)
                $writer.Write([uint16]1)
                $writer.Write([uint16]24)
                $writer.Write([uint32]$n)
                $writer.Write([uint32]($i+($case -eq 'gap' -and $i)))
                $stamp=40000000000L+$i*66666000L
                if($case -eq 'shifted' -and $i){$stamp++}
                if($case -eq 'duplicate' -and $i){$stamp=40000000000L}
                $writer.Write([uint64]$stamp)
                $writer.Flush()
                if($case -eq 'oversized'){break}
                $writer.Write([byte[]](0,0,0,1))
                if($case -eq 'short' -and $i){break}
                $writer.Write([byte[]](38,1))
            }
            $writer.Dispose()
            $client.Dispose()
            if(!$child.WaitForExit(5000)){throw "Timeout ($case)"}
            $want=if($case -in 'short','oversized'){2}elseif($case -in 'duplicate','gap'){3}else{0}
            if($child.ExitCode -ne $want){throw "Receiver $case exit=$($child.ExitCode)"}
            if($case -in 'valid','duplicate','shifted','gap'){
                @('seq,rgb_id,frame,rgb_ns,center_ns,imu_ns,imu_seq,span_ns,bound_ns,flags,warning,epoch,delivered,gx,gy,gz,ax,ay,az,sof0,sof,publish_ns,host_us',
                   '1,0,20,40000000000,0,0,0,0,0,0,0,0,1,1,2,3,4,5,6,1000000000,0,0,0',
                   '2,1,22,40066666000,0,0,0,0,0,0,0,0,1,1,2,3,4,5,6,1000000000,0,0,0') |Set-Content "$dir/triplets.csv" -Encoding ascii
                Push-Location $dir
                try{
                    & $exe --audit
                    if(($LASTEXITCODE -eq 0) -ne ($case -eq 'valid')){throw "Audit unexpectedly accepted/rejected $case"}
                    if($case -eq 'gap'){
                        $rows=(Get-Content triplets.csv) -replace '^2,1,22,','2,2,22,'
                        $rows|Set-Content triplets.csv -Encoding ascii
                        & $exe --audit
                        if(!$LASTEXITCODE){throw 'steady source gap accepted'}
                        $rows -replace ',1000000000,0,0,0$',',39000000000,0,0,0'|Set-Content triplets.csv -Encoding ascii
                        & $exe --audit
                        if($LASTEXITCODE){throw 'shared boot gap classified as loss in transit'}
                    }
                }finally{Pop-Location}
            }
            Write-Output "PASS $case"
        }finally{
            $socket.Stop()
            if($child -and !$child.HasExited){$child.Kill();$child.WaitForExit()}
        }
    }
}finally{
    foreach($case in $paths){
        $dir=Join-Path $base $case
        foreach($file in 'out.txt','err.txt','h265.csv','triplets.csv'){
            $f=Join-Path $dir $file
            if(Test-Path -LiteralPath $f){Remove-Item -LiteralPath $f}
        }
        if((Test-Path -LiteralPath $dir) -and !(Get-ChildItem -LiteralPath $dir -Force)){Remove-Item -LiteralPath $dir}
    }
    if((Test-Path -LiteralPath $base) -and !(Get-ChildItem -LiteralPath $base -Force)){Remove-Item -LiteralPath $base}
}
