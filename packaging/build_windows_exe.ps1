param(
    [string]$Version = "2.7.0"
)

$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BuildDir = Join-Path $RootDir "build\win64"
$StageDir = Join-Path $BuildDir "payload"
$OutDir = Join-Path $RootDir "dist"

Write-Host "[build_windows_exe.ps1] Building native MSVC OpenGacha.exe + Inno Setup 6 installer v$Version..."

if (Test-Path $BuildDir) {
    Remove-Item -Path $BuildDir -Recurse -Force
}
New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null

# 1. Stage clean application payload
$TopFiles = @(
    "opengacha.py",
    "openzenless.py",
    "requirements.txt",
    "texture_sections_index.json",
    "README.md",
    "game_module.json",
    "branch_manifest.json",
    "LICENSE"
)
foreach ($f in $TopFiles) {
    $src = Join-Path $RootDir $f
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination (Join-Path $StageDir $f) -Force
    }
}

# Normalize run.bat to strict Windows CRLF line endings
$RunBatSrc = Join-Path $RootDir "run.bat"
$RunBatDst = Join-Path $StageDir "run.bat"
$RunBatRaw = [System.IO.File]::ReadAllText($RunBatSrc, [System.Text.Encoding]::UTF8)
$RunBatCrlf = ($RunBatRaw -replace "`r`n", "`n" -replace "`r", "`n" -replace "`n", "`r`n")
[System.IO.File]::WriteAllText($RunBatDst, $RunBatCrlf, (New-Object System.Text.UTF8Encoding($false)))

$TopDirs = @("opengacha", "openzenless", "openhkrpg", "openendfield", "assets", "docs")
foreach ($d in $TopDirs) {
    $src = Join-Path $RootDir $d
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination (Join-Path $StageDir $d) -Recurse -Force
    }
}

$PkgStage = Join-Path $StageDir "packaging"
New-Item -ItemType Directory -Path $PkgStage -Force | Out-Null
Copy-Item -Path (Join-Path $RootDir "packaging\bootstrap_env.sh") -Destination (Join-Path $PkgStage "bootstrap_env.sh") -Force

# Remove Python cache artifacts
Get-ChildItem -Path $StageDir -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
Get-ChildItem -Path $StageDir -File -Recurse -Filter "*.pyc" -ErrorAction SilentlyContinue | Remove-Item -Force

# Copy native MSVC Rust binaries
$RsExe = Join-Path $RootDir "target\x86_64-pc-windows-msvc\release\opengacha-rs.exe"
$FfiDll = Join-Path $RootDir "target\x86_64-pc-windows-msvc\release\opengacha_ffi.dll"
if (-not (Test-Path $RsExe)) {
    throw "Missing MSVC Rust CLI binary: $RsExe"
}
if (-not (Test-Path $FfiDll)) {
    throw "Missing MSVC Rust FFI library: $FfiDll"
}
$BinDir = Join-Path $StageDir "bin"
New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
Copy-Item -Path $RsExe -Destination (Join-Path $BinDir "opengacha-rs.exe") -Force
Copy-Item -Path $FfiDll -Destination (Join-Path $BinDir "opengacha_ffi.dll") -Force

# 2. Generate .ico, payload.ver, and opengacha.rc (NO 101 RCDATA payload.zip!)
$IcoPath = Join-Path $BuildDir "opengacha.ico"
$RcPath = Join-Path $BuildDir "opengacha.rc"
$VerPath = Join-Path $BuildDir "payload.ver"
$LogoPng = Join-Path $RootDir "assets\OpenGacha_AppLogo.png"
[System.IO.File]::WriteAllText($VerPath, $Version, (New-Object System.Text.UTF8Encoding($false)))

$GenScript = Join-Path $BuildDir "gen_rc.py"
@'
import io, re, struct, sys
from pathlib import Path
from PIL import Image

logo = Path(sys.argv[1])
ico = Path(sys.argv[2])
rc = Path(sys.argv[3])
version = sys.argv[4]

img = Image.open(logo).convert("RGBA")
canvas = Image.new("RGBA", (256, 256), (11, 12, 15, 255))
img.thumbnail((256, 256), Image.Resampling.LANCZOS)
canvas.paste(img, ((256 - img.width) // 2, (256 - img.height) // 2), img)
buf = io.BytesIO()
canvas.save(buf, format="PNG")
png_bytes = buf.getvalue()

hdr = struct.pack("<HHH", 0, 1, 1)
entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png_bytes), 22)
ico.write_bytes(hdr + entry + png_bytes)

nums = [int(x) for x in re.findall(r"\d+", version)[:3]]
while len(nums) < 3:
    nums.append(0)
ver_csv = f"{nums[0]},{nums[1]},{nums[2]},0"

rc.write_text(
    f'1 ICON "opengacha.ico"\n'
    f'102 RCDATA "payload.ver"\n'
    f'1 VERSIONINFO\n'
    f'FILEVERSION {ver_csv}\n'
    f'PRODUCTVERSION {ver_csv}\n'
    f'BEGIN\n'
    f'  BLOCK "StringFileInfo"\n'
    f'  BEGIN\n'
    f'    BLOCK "040904B0"\n'
    f'    BEGIN\n'
    f'      VALUE "CompanyName", "bcan77"\n'
    f'      VALUE "FileDescription", "OpenGacha - Multi-Game Asset Launcher & Studio"\n'
    f'      VALUE "FileVersion", "{version}"\n'
    f'      VALUE "InternalName", "OpenGacha"\n'
    f'      VALUE "LegalCopyright", "Copyright (c) OpenGacha Contributors (Apache-2.0)"\n'
    f'      VALUE "OriginalFilename", "OpenGacha.exe"\n'
    f'      VALUE "ProductName", "OpenGacha"\n'
    f'      VALUE "ProductVersion", "{version}"\n'
    f'    END\n'
    f'  END\n'
    f'  BLOCK "VarFileInfo"\n'
    f'  BEGIN\n'
    f'    VALUE "Translation", 0x0409, 1200\n'
    f'  END\n'
    f'END\n'
    f'1 24 "win_launcher.manifest"\n',
    encoding="utf-8",
)
'@ | Set-Content -Path $GenScript -Encoding UTF8
python $GenScript $LogoPng $IcoPath $RcPath $Version
if ($LASTEXITCODE -ne 0) { throw "Failed to generate icon/rc resources." }

Copy-Item -Path (Join-Path $RootDir "packaging\win_launcher.manifest") -Destination (Join-Path $BuildDir "win_launcher.manifest") -Force

# 3. Compile resources & native MSVC launcher (/MT static CRT, /MANIFEST:NO)
$ResPath = Join-Path $BuildDir "opengacha.res"
$LauncherExe = Join-Path $StageDir "OpenGacha.exe"
Push-Location $BuildDir
try {
    & rc.exe /nologo /fo $ResPath $RcPath
    if ($LASTEXITCODE -ne 0) { throw "rc.exe failed with exit code $LASTEXITCODE" }
} finally {
    Pop-Location
}

$ObjFile = Join-Path $BuildDir "win_launcher.obj"
& cl.exe /nologo /std:c++17 /O2 /MT /EHsc /utf-8 /DUNICODE /D_UNICODE /D_CRT_SECURE_NO_WARNINGS `
    "/Fo:$ObjFile" `
    "/Fe:$LauncherExe" `
    (Join-Path $RootDir "packaging\win_launcher.cpp") `
    $ResPath `
    /link /MANIFEST:NO /SUBSYSTEM:WINDOWS user32.lib gdi32.lib shell32.lib
if ($LASTEXITCODE -ne 0) { throw "cl.exe failed with exit code $LASTEXITCODE" }

# 4. Verify PE imports, sections, and zero trailing overlay on all 3 native binaries
$VerifyScript = Join-Path $BuildDir "verify_pe.py"
@'
import pathlib, re, struct, sys

def inspect_pe(path: pathlib.Path):
    data = path.read_bytes()
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_off:pe_off+4] == b"PE\x00\x00", f"Not a PE file: {path}"
    num_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    assert magic == 0x20B, f"Expected PE32+ (0x20B), got {magic:#x} for {path}"
    imp_rva, imp_sz = struct.unpack_from("<II", data, opt_off + 112 + 8)
    sec_off = opt_off + opt_sz
    sections = []
    sec_names = []
    max_end = 0
    for i in range(num_sec):
        o = sec_off + i * 40
        raw_name = data[o:o+8].split(b"\x00", 1)[0].decode("ascii", "replace")
        sec_names.append(raw_name)
        vsz, va, rsz, raw = struct.unpack_from("<IIII", data, o + 8)
        sections.append((va, max(vsz, rsz), raw))
        if raw > 0 and rsz > 0:
            max_end = max(max_end, raw + rsz)

    def rva_to_off(rva: int) -> int:
        for va, sz, raw in sections:
            if va <= rva < va + sz:
                return raw + (rva - va)
        raise ValueError(f"Unmapped RVA {rva:#x} in {path}")

    dlls = []
    if imp_rva and imp_sz:
        pos = rva_to_off(imp_rva)
        while True:
            orig_ft, ts, fwd, name_rva, ft = struct.unpack_from("<IIIII", data, pos)
            if orig_ft == 0 and name_rva == 0 and ft == 0:
                break
            no = rva_to_off(name_rva)
            end = data.index(b"\x00", no)
            dlls.append(data[no:end].decode("ascii", "replace"))
            pos += 20
    return dlls, sec_names, len(data) - max_end, len(data)

forbidden = ("vcruntime140", "msvcp140", "libstdc++", "libgcc", "libwinpthread")
for idx, raw_p in enumerate(sys.argv[1:]):
    p = pathlib.Path(raw_p)
    imports, sec_names, overlay, sz = inspect_pe(p)
    print(f"{p.name}: size={sz} bytes, overlay={overlay}, sections={sec_names}")
    print(f"{p.name}: imports={imports}")
    bad = [d for d in imports if any(tok in d.lower() for tok in forbidden)]
    if bad:
        sys.exit(f"ERROR: {p.name} has forbidden runtime DLL imports: {bad}")
    if idx == 0:
        gnu_secs = [s for s in sec_names if re.match(r"^/\d+$", s)]
        if gnu_secs:
            sys.exit(f"ERROR: {p.name} contains GNU COFF debug sections: {gnu_secs}")
        if overlay != 0:
            sys.exit(f"ERROR: {p.name} has unexpected trailing overlay ({overlay} bytes)")
'@ | Set-Content -Path $VerifyScript -Encoding UTF8
python $VerifyScript $LauncherExe (Join-Path $BinDir "opengacha-rs.exe") (Join-Path $BinDir "opengacha_ffi.dll")
if ($LASTEXITCODE -ne 0) { throw "PE verification failed." }

# 5. Locate or install Inno Setup 6 and build installer EXE
$Iscc = $null
$CmdIscc = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
if ($CmdIscc) {
    $Iscc = $CmdIscc.Source
} elseif (Test-Path "C:\Program Files (x86)\Inno Setup 6\ISCC.exe") {
    $Iscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
} else {
    Write-Host "[build_windows_exe.ps1] Installing Inno Setup 6 via Chocolatey..."
    choco install -y innosetup --no-progress
    if ($LASTEXITCODE -ne 0) { throw "choco install innosetup failed." }
    if (Test-Path "C:\Program Files (x86)\Inno Setup 6\ISCC.exe") {
        $Iscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    } else {
        $Iscc = (Get-Command "ISCC.exe" -ErrorAction Stop).Source
    }
}

$VerNums = [regex]::Matches($Version, '\d+') | ForEach-Object { $_.Value }
while ($VerNums.Count -lt 3) { $VerNums += "0" }
$VerInfo = "{0}.{1}.{2}.0" -f $VerNums[0], $VerNums[1], $VerNums[2]

$IssPath = Join-Path $RootDir "packaging\opengacha.iss"
& $Iscc "/DMyAppVersion=$Version" "/DMyVerInfo=$VerInfo" "/DMyStageDir=$StageDir" "/DMyOutDir=$OutDir" "/DMyIconFile=$IcoPath" $IssPath
if ($LASTEXITCODE -ne 0) { throw "ISCC.exe failed with exit code $LASTEXITCODE" }

$OutExe = Join-Path $OutDir "OpenGacha-$Version-x86_64.exe"
if (-not (Test-Path $OutExe)) {
    throw "Expected installer not found: $OutExe"
}
$SizeMb = [Math]::Round((Get-Item $OutExe).Length / 1MB, 2)
Write-Host "[build_windows_exe.ps1] Built $OutExe ($SizeMb MiB)"
