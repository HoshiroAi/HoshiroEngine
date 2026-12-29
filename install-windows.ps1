# SPDX-License-Identifier: Apache-2.0
#requires -Version 5.1
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
# Адрес и SHA-256 относятся к конкретному выпуску. Загрузку делает Linux-ПК.
$setup = 'set -eu; cd ~; d=$(mktemp -d .hoshiro.XXXXXXXX); cleanup() { rm -f $d/install.sh; rmdir $d; }; trap cleanup EXIT; curl -q -fsSL --proto =https --proto-redir =https https://github.com/HoshiroAi/HoshiroEngine/releases/download/v0.4.12-beta.1/install.sh -o $d/install.sh; test $(sha256sum $d/install.sh | cut -c1-64) = 855a1a5a84a537793071de7fb8ed38a44ec14931d64a35f3ddc66645958a698a || { echo SHA-256 >&2; exit 1; }; sh $d/install.sh'
$forward = '-o ForwardAgent=no -o ExitOnForwardFailure=yes -L 127.0.0.1:8080:127.0.0.1:8080'

function New-HoshiroLauncher([string]$program, [string]$arguments) {
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not $desktop) { throw 'Не удалось найти рабочий стол.' }
    $path = Join-Path $desktop 'HoshiroEngine.lnk'
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($path)
    if ((Test-Path -LiteralPath $path) -and $link.Description -ne 'HoshiroEngine Chat') {
        throw 'Ярлык HoshiroEngine уже занят другой программой.'
    }
    $link.TargetPath = $program
    $link.Arguments = $arguments
    $link.Description = 'HoshiroEngine Chat'
    $link.Save()
    Write-Host "Ярлык готов. После запуска откройте http://127.0.0.1:8080/ и оставьте окно подключения открытым."
    if ((Read-Host 'Запустить сейчас? [1 — да, Enter — позже]') -eq '1') {
        Start-Process -FilePath $path
    }
}

function Install-Hoshiro {
    Write-Host 'HoshiroEngine для Windows'
    Write-Host '1. Установить на этом ПК в WSL2 с systemd и GeForce RTX 30 (экспериментально)'
    Write-Host '2. Установить или обновить движок и настроить модели на Linux-ПК по SSH'
    Write-Host '3. Подключиться к уже работающему серверу по SSH'
    Write-Host '0. Выход'
    $choice = Read-Host 'Выберите действие [1/2/3/0]'
    if ($choice -eq '0') { return }
    if ($choice -eq '1') {
        $wsl = (Get-Command wsl.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
        if (-not $wsl) { throw 'Требуется WSL2 с настроенным Linux. Можно выбрать подключение по SSH.' }
        $probe = 'grep -qi microsoft-standard-wsl2 /proc/sys/kernel/osrelease && test -d /run/systemd/system && command -v curl && command -v sha256sum'
        & $wsl --exec sh -c $probe
        if ($LASTEXITCODE -ne 0) { throw 'Проверьте дистрибутив по умолчанию, WSL2, systemd, curl и sha256sum.' }
        & $wsl --exec sh -c ('export PATH=$PATH:/usr/lib/wsl/lib && ' + $setup)
        if ($LASTEXITCODE -ne 0) { throw 'Установка в WSL2 прервана. Можно выбрать подключение по SSH.' }
        New-HoshiroLauncher $wsl '--exec sh -c "export PATH=$PATH:/usr/lib/wsl/lib && exec ~/.local/bin/hoshiro serve"'
        return
    }
    if ($choice -notin @('2','3')) { throw 'Неизвестный вариант.' }
    $ssh = (Get-Command ssh.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    if (-not $ssh) { throw 'Установите компонент Windows «Клиент OpenSSH».' }
    $target = Read-Host 'Адрес SSH (user@host)'
    if ($target -cnotmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.-]*\z') {
        throw 'Укажите адрес в формате user@host.'
    }
    if ($choice -eq '2') {
        & $ssh -t -o ForwardAgent=no $target "sh -c '$setup'"
        if ($LASTEXITCODE -ne 0) { throw 'Установить движок через SSH не удалось.' }
        New-HoshiroLauncher $ssh "-t $forward $target ~/.local/bin/hoshiro serve"
    } else {
        New-HoshiroLauncher $ssh "-NT $forward $target"
    }
}

Install-Hoshiro
