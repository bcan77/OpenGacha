# Windows Code Signing, SmartScreen & Malware False-Positive Guide

OpenGacha's Windows release pipeline is engineered to minimize both **Windows SmartScreen** friction and **Windows Defender ML (`Wacatac` `!ml`)** false positives:

- **Native MSVC + Static CRT (`+crt-static`)**: `build-windows-rust` compiles `opengacha-rs.exe` and `opengacha_ffi.dll` natively on `windows-latest` with `.cargo/config.toml` (`+crt-static`) and `og-acl/build.rs` `.static_crt(true)`. Both binaries embed **zero** `VCRUNTIME140.dll`, `MSVCP140.dll`, or MinGW runtime DLL imports (enforced in CI and `packaging/build_windows_exe.sh`).
- **PE `VERSIONINFO` Metadata**: `crates/og-cli/build.rs` and `crates/og-ffi/build.rs` embed `ProductName`, `FileDescription`, `CompanyName`, `LegalCopyright`, `OriginalFilename`, and `FileVersion` via `winres`.
- **Authenticode-safe `RT_RCDATA` Payload**: `OpenGacha-<version>-x86_64.exe` stores its payload as a standard PE resource with zero raw trailing overlay and zero `-ExecutionPolicy Bypass` flags.
- **Automated VirusTotal Scanning**: `.github/workflows/release.yml` submits every release binary using `VIRUSTOTAL_API_KEY` and appends direct SHA-256 report links to the GitHub Release notes.

---

## SmartScreen Reality Check (2025–2026)

1. **EV certificates no longer grant instant SmartScreen bypass.** Microsoft evaluates both **publisher identity** and **per-hash download velocity**; even signed new releases experience a short warm-up window.
2. **Self-signed certs never clear SmartScreen** for other users' machines.
3. **Custom EXE stubs & portable ZIPs:** If an outer `.exe` is signed but unpacks an *unsigned* inner `.exe`/`.dll`, SmartScreen and Defender still inspect the inner binaries. Always sign every layer.
4. **Unsigned releases reset reputation per SHA-256:** Every version gets a new hash until trusted by a CA or distributed through a Store channel.

---

## Distribution & Signing Options

### Option 1: Microsoft Store via MSIX (\$0 Individual Account — Best Free No-SmartScreen Path)
- Microsoft waived the old \$19 individual registration fee at **https://storedeveloper.microsoft.com** (quick government ID + selfie check).
- Packaging the app as **MSIX** and publishing on the Microsoft Store means **Microsoft re-signs the package for free** upon certification — users install with **zero SmartScreen warnings** and automatic updates.

### Option 2: Package Managers — Scoop / WinGet (\$0, No Browser Mark-of-the-Web)
- Distributing via **Scoop** (`bucket/opengacha.json`) or **WinGet** (`winget install`) lets users install cleanly from the terminal without triggering browser download `Zone.Identifier` SmartScreen prompts.

### Option 3: SignPath Foundation (\$0/yr for Eligible OSS)
- Already wired in `.github/workflows/release.yml` via `SIGNPATH_API_TOKEN` (secret) and `SIGNPATH_ORGANIZATION_ID` (variable).
- *Note:* SignPath enforces manual maturity/adoption and policy review criteria; projects rejected today can re-apply once download volume grows.

### Option 4: Azure Trusted Signing / Artifact Signing (~\$9.99/mo)
- Microsoft-native cloud HSM with streamlined reputation ramp. Already wired in `.github/workflows/release.yml` (`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_TRUSTED_SIGNING_ENDPOINT`, `AZURE_CERT_PROFILE_NAME`).
- *Note:* Public-trust individual identity validation is region-limited (primarily US, CA, EU, UK).

### Option 5: Certum Open Source + SimplySign (~\$50–\$100/yr, Global)
- Cheapest globally available publicly trusted CA certificate for open-source developers.
- Uses **SimplySign** cloud HSM (`http://time.certum.pl` RFC 3161 timestamping) instead of requiring a physical USB token; best suited to local release signing or a self-hosted runner because SimplySign sessions require mobile 2FA activation.

---

## Clearing Defender `!ml` False Positives (Free, Per Release)

If Windows Defender flags a freshly built binary (for example `Trojan:Win32/Wacatac.C!ml`), submit it at:
- **https://www.microsoft.com/en-us/wdsi/filesubmission** (*Software developer* → *Incorrectly detected as malware*).
- *Note:* WDSI requires interactive Microsoft account login and has no public API for unattended CI automation.
- Keep `SHA256SUMS.txt` and VirusTotal report links published on every GitHub Release.
