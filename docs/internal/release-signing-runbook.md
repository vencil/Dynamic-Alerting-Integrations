---
title: "Release Signing Runbook"
tags: [release, security, supply-chain, internal]
audience: [maintainers]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---

# Release Signing Runbook

給維護者：`tools/v*` 發布物目前怎麼簽章、簽章步驟失敗怎麼修、客戶要求其他簽章方式時怎麼處理。客戶怎麼驗章在 [Migration Toolkit 安裝手冊](../migration-toolkit-installation.md#signature-verification)。

| 層 | 內容 | 狀態 |
|---|---|---|
| [Layer 1](#layer-1cosign-keyless--sbom) | cosign keyless 簽章＋SBOM | 每次 `tools/v*` 都做 |
| [Layer 2](#layer-2客戶要求才啟用) | GPG、Windows Authenticode | 預設不做，客戶提出才啟用 |
| [Layer 3](#layer-3不預先準備) | HSM、FIPS、SLSA 等企業合規 | 不預先準備，個案評估 |

不一次全做，是因為每種簽章都是長期承諾：每次發布都要一起成功，任一種壞掉就卡住發布。

## Layer 1：cosign keyless ＋ SBOM

簽章在 `release.yaml` 的 `release-da-tools` 與 `release-recipe-preview` job，簽與驗都由 `scripts/tools/dx/release_publish.py` 執行；cosign、syft 的版本釘在 `toolchain/`：

| 對象 | 怎麼簽 |
|---|---|
| 映像（da-tools、recipe-preview） | `release_publish.py image --sign`：掃描通過後、建立正式 tag **之前**，對 digest 簽章並驗回。不簽 tag，因為 tag 可以移動 |
| Release 上的檔案（CLI 壓縮檔、離線映像 tar、SPDX 與 CycloneDX SBOM） | `release_publish.py assets`：算出 `SHA256SUMS`，只簽這一份，產出 `SHA256SUMS.sigstore.json` 並驗回，再上傳 |

兩條 job 在推任何東西之前都先跑 `release_publish.py signing-check`，真簽、真驗一個小檔（每次多一筆公開的 Rekor 紀錄）。PR 上的 Python Tests 用本地金鑰跑同一個函式；GitHub 身分那一段只有 tag run 測得到。

這兩條 job 必須有 `id-token: write` 權限，cosign 才能用 GitHub 的身分取得臨時憑證。

發布後抽查一個檔案，確認安裝手冊的指令仍對得上：

```bash
make verify-release TAG=tools/v<X.Y.Z> ARTEFACT=da-parser-linux-amd64.tar.gz
```

### 失敗與修法

| 症狀 | 可能原因 | 做法 |
|---|---|---|
| 安裝 cosign 的步驟失敗 | 下載失敗，或 sha256 與 `toolchain/cosign.env` 不符 | 重跑；不符時對照上游的 `cosign_checksums.txt` |
| `Check that signing works` 失敗 | 拿不到 OIDC token | 確認 job 的 `permissions` 有 `id-token: write` |
| 客戶驗證時說 certificate identity 不符 | 檔案不是從本 repo 的 tag 發布的，或是維護者手動發布的那一版 | 請客戶確認下載來源；比對驗證腳本印出的預期身分 |
| 客戶驗證時連不到 Sigstore | Sigstore 服務異常，或客戶環境不能對外 | 依[安裝手冊](../migration-toolkit-installation.md)的〈Air-gapped 環境驗章〉，用 `--trusted-root` 離線驗 |

## Layer 2：客戶要求才啟用

1. 客戶用 `signing-request` issue 範本提出，說明要哪種方式、用途。
2. 24–48 小時內回覆，確認是單次發布還是每次發布。
3. 照下面對應的小節啟用。
4. 請客戶先驗一個樣本發布。
5. 若是每次發布都要，把步驟寫進 `release.yaml`，並在安裝手冊補上驗證方式。

### 2a. GPG

適合離線環境、不接受 Sigstore 透明日誌，或政策指定 GPG 的客戶。

要準備：

- 長期金鑰（建議 ed25519，另備 RSA 4096；效期 4 年）。主金鑰離線存在硬體 token。
- CI 用的子金鑰：存成 `GPG_SIGNING_KEY`（加密過的 ASCII armor）、`GPG_SIGNING_KEY_PASSPHRASE`、`GPG_KEY_ID` 三個 secret。
- 公鑰發布到 keys.openpgp.org，並寫進 README 與安裝手冊。
- 維護者換手時要輪替子金鑰，並與客戶談好已發布的版本要不要重簽。

`release.yaml` 要加的步驟（action 要換成固定的 commit SHA）：

```yaml
- name: Import GPG signing key
  uses: crazy-max/ghaction-import-gpg@v6
  with:
    gpg_private_key: ${{ secrets.GPG_SIGNING_KEY }}
    passphrase: ${{ secrets.GPG_SIGNING_KEY_PASSPHRASE }}

- name: GPG sign release archives
  env:
    GPG_KEY_ID: ${{ secrets.GPG_KEY_ID }}
  run: |
    set -euo pipefail
    cd "$RUNNER_TEMP/da-guard-bin"
    for f in *.tar.gz *.zip SHA256SUMS; do
      gpg --batch --yes --pinentry-mode loopback \
          --local-user "$GPG_KEY_ID" \
          --armor --detach-sign --output "${f}.asc" "$f"
    done
```

簽完要跟其他檔案一起上傳，所以步驟必須排在上傳之前。cosign 照常執行，等於兩種簽章並存，文件要寫兩套驗證方式。

### 2b. Windows Authenticode

適合直接跑 Windows 執行檔、被 SmartScreen 警告擋住的客戶。

- 要買 Code Signing 憑證（一般約 $300／年，EV 約 $500–$3000／年）。EV 需要法人驗證，約 1–2 週。
- 金鑰必須存在 HSM 或 USB token。
- CI 要加一個 Windows runner：簽完再重新壓縮。

```text
signtool sign /n "<subject>" /tr http://timestamp.digicert.com /td sha256 /fd sha256 da-parser-windows-amd64.exe
```

成本高，等客戶需求確定再買。

## Layer 3：不預先準備

下列需求等客戶正式提出（RFP）再個案評估，通常要與客戶的資安架構師一起設計獨立流程，不放進 `release.yaml`：

- 簽章金鑰存在 HSM、FIPS 140-2 硬體 token。
- SLSA Level 2／3、in-toto attestation：需要隔離的建置環境與來源證明。
- 可重現建置：Go 大致可以，Docker layer 需要換建置工具。
- 21 CFR Part 11／GxP：需要 SOP、稽核紀錄與人員身分驗證，不只是技術問題。
- 指定地區的 CA 或時戳服務。

## 新維護者檢查清單

- [ ] 自己的 GitHub 帳號有推 tag 的權限。
- [ ] 看過一次完整的 `release-da-tools` run（簽章、SBOM、上傳）。
- [ ] 用 `make verify-release` 驗過一個已發布的檔案。
- [ ] 知道 `signing-request` issue 範本在哪（`.github/ISSUE_TEMPLATE/signing-request.md`）。
