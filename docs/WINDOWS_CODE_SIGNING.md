# Windows Code Signing & SmartScreen Trust Guide

OpenGacha's Windows launcher (`OpenGacha-<version>-x86_64.exe`) is now packaged with an **Authenticode-safe `RT_RCDATA` PE resource payload** (no raw trailing overlay), clean `VERSIONINFO` metadata, and zero `-ExecutionPolicy Bypass` flags, so signatures remain 100% valid after signing and trigger far fewer heuristic flags.

> **Important:** A self-signed certificate does **not** remove Windows SmartScreen warnings on other users' machines. To remove SmartScreen warnings for everyone, the binary must be signed by a trusted Certificate Authority (CA).

---

## Option 1: SignPath Foundation (Recommended — \$0/yr for Open Source)

OpenGacha is licensed under **Apache-2.0**, which qualifies for free OV code signing via the [SignPath Foundation](https://signpath.org/).

1. Apply at https://signpath.org/ using the `bcan77/OpenGacha` repository (Apache-2.0, public GitHub Releases built exclusively by GitHub Actions).
2. In SignPath, create project slug `opengacha` and signing policy `release-signing` (connected to `.github/workflows/release.yml`).
3. Add the following to GitHub **Settings → Secrets and variables → Actions**:
   - **Secret:** `SIGNPATH_API_TOKEN`
   - **Variable:** `SIGNPATH_ORGANIZATION_ID`
   - *(Optional Variables)*: `SIGNPATH_PROJECT_SLUG` (default `opengacha`), `SIGNPATH_POLICY_SLUG` (default `release-signing`)
4. Tag a release (`git tag v2.0.1 && git push origin v2.0.1`). The `sign-windows` job automatically submits the artifact, waits for approval, verifies the signature, and publishes the signed `.exe` + `SHA256SUMS.txt`.

*(Note: Windows displays the publisher as **SignPath Foundation**, which already builds trusted SmartScreen reputation.)*

---

## Option 2: Azure Trusted Signing (~\$9.99/mo, Your Own Publisher Name)

If you want your own legal/developer name displayed on the SmartScreen prompt and near-instant Microsoft reputation trust:

1. Create an Azure Trusted Signing account and Certificate Profile with identity validation.
2. Configure federated OIDC credentials between GitHub Actions and Microsoft Entra ID.
3. Add these GitHub **Secrets & Variables**:
   - **Secrets:** `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`
   - **Variables:** `AZURE_TRUSTED_SIGNING_ENDPOINT`, `AZURE_CERT_PROFILE_NAME`
4. `.github/workflows/release.yml` automatically detects those variables and signs via `azure/trusted-signing-action`.

---

## Option 3: Traditional OV/EV Certificate (`.pfx` — e.g. Certum Open Source)

1. Store your base64-encoded `.pfx` as GitHub secret `WINDOWS_CERT_PFX_B64` (and optional `WINDOWS_CERT_PASSWORD`).
2. For local cross-compiled signing on Linux/macOS (requires `osslsigncode`):
   ```bash
   WINDOWS_SIGN_PFX=/path/to/cert.pfx WINDOWS_SIGN_PASS="secret" \
     bash packaging/build_windows_exe.sh 2.0.0
   ```
   This automatically signs both `opengacha-rs.exe` (before embedding into `payload.zip`) and the final `dist/OpenGacha-2.0.0-x86_64.exe` using SHA-256 + RFC 3161 timestamping.

---

## Bonus: Reduce Defender False Positives After Every Release

If Windows Defender flags a freshly signed release before reputation warms up, submit it as a developer false positive at:
https://www.microsoft.com/en-us/wdsi/filesubmission
