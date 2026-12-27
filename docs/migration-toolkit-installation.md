---
title: "Migration Toolkit 安裝"
tags: [migration, toolkit, installation, da-guard, da-tools, phase-c, v2.8.0]
audience: [platform-engineers, sre, customer-ops]
version: v2.9.0
lang: zh
---

# Migration Toolkit 安裝

> **Language / 語言：** **中文 (Current)** | [English](./migration-toolkit-installation.en.md)

給要把工具裝進自己環境、或要驗證檔案來源的平台工程師。每個 [Release](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 都提供下面三種形式。v2.9.0 及更早的檔案掛在 `tools/v2.9.0` 這類 tag 底下，下面的 `TAG` 要改成那樣寫：

| 你的環境 | 用哪種 | 裡面有什麼 |
|---|---|---|
| 連得到 `ghcr.io` | [Docker](#路徑-adocker-pull-from-ghcrio) | 全部工具 |
| 不用 Docker，只要在 CI 檢查 conf.d | [執行檔](#路徑-bstatic-binary-download) | 只有 `da-guard`、`da-parser` |
| 完全不能對外 | [離線匯入](#路徑-cair-gapped-tar-import) | 全部工具 |

⚠️ **要遷移規則就選 Docker 或離線匯入。** 遷移用的 `da-tools migrate` 沒有單獨的執行檔。v2.9.0 映像裡的還是舊版，做法不同，新版映像發布前見[遷移指南](migration-guide.md#原樣搬規則)的替代做法。 <!-- image-caveat: v2.9.0 -->

升級就是用新版號重做一次同樣的步驟。跨主版號前先讀 Release 說明裡的 Breaking changes。

## 路徑 A：Docker pull from ghcr.io

```bash
docker pull ghcr.io/vencil/da-tools:v0.0.0-dev

# 跑單次命令
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev --help
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev guard --help

# 掛 conf.d 進去跑 guard
docker run --rm \
    -v "$(pwd)/conf.d:/conf.d:ro" \
    ghcr.io/vencil/da-tools:v0.0.0-dev \
    guard defaults-impact --config-dir /conf.d --required-fields cpu,memory
```

映像支援 amd64 與 arm64，已內含 `da-guard` 與 `da-parser`，不用另外安裝或設定路徑。

---

## 路徑 B：Static binary download

| 工具 | 用途 |
|---|---|
| `da-guard` | 檢查 conf.d：格式、數量上限、多餘的覆寫（[說明](cli-reference.md#guard)） |
| `da-parser` | 讀規則檔，檢查能不能移植到標準 Prometheus（[說明](cli-reference.md#parser)） |

檔名是 `<工具>-<os>-<arch>.tar.gz`，Windows 是 `.zip`；`os` 為 `linux`、`darwin`、`windows`，`arch` 為 `amd64`、`arm64`。同一個 Release 的 `SHA256SUMS` 列出每個檔案的 hash。執行檔不需要額外的函式庫。

### 安裝範例（Linux/macOS）

```bash
# 下載 + 驗 hash + 解壓 + 放 PATH
TAG=v0.0.0-dev    # 版號在發版時蓋上；可換成你要安裝的實際 release tag
OS=linux            # or darwin, windows
ARCH=amd64          # or arm64
URL=https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/${TAG}

curl -fsSLO "${URL}/da-guard-${OS}-${ARCH}.tar.gz"   # 保留原檔名，SHA256SUMS 才對得上
curl -fsSLo SHA256SUMS "${URL}/SHA256SUMS"

# 驗 hash：不符時印出 FAILED、結束碼非零——看到 FAILED 就停，不要往下裝
awk -v f="da-guard-${OS}-${ARCH}.tar.gz" '$2 == f' SHA256SUMS | sha256sum --check -

tar xzf da-guard-${OS}-${ARCH}.tar.gz
sudo install -m 0755 da-guard-${OS}-${ARCH} /usr/local/bin/da-guard
da-guard --version    # 應印出 da-guard v0.0.0-dev
```

### 安裝範例（Windows）

```powershell
$TAG = "v0.0.0-dev"    # Filled in at release time; replace with the tag you want
$Url = "https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/$TAG"

$File = "da-guard-windows-amd64.zip"
Invoke-WebRequest -Uri "$Url/$File" -OutFile $File
Invoke-WebRequest -Uri "$Url/SHA256SUMS" -OutFile SHA256SUMS

# 比對 hash：不符就停下來
$Line = Select-String -Path SHA256SUMS -SimpleMatch $File | Select-Object -First 1
if (-not $Line) { throw "SHA256SUMS 裡找不到 $File" }
$Want = ($Line.Line -split '\s+')[0]
if ((Get-FileHash $File -Algorithm SHA256).Hash -ne $Want) { throw "hash 不符，不要安裝" }

Expand-Archive -Path $File -DestinationPath .
# 把 da-guard-windows-amd64.exe 移到 PATH 裡的目錄
```

---

## 路徑 C：Air-gapped tar import

匯出的映像只有 amd64。

```bash
TAG=v0.0.0-dev    # 版號在發版時蓋上；可換成你要安裝的實際 release tag
VER=${TAG##*v}

# 1.–2. 下載 image tar，驗簽章與 hash（腳本的取得方式見下方 Signature Verification）
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.tar.gz" --download-dir "da-tools-v${VER}"

# 3. 把整個 da-tools-v${VER}/ 搬到 air-gapped 環境（USB / 內網 file transfer / etc.）

# 4. 在 air-gapped 環境裡 import 進本地 docker
gunzip -c "da-tools-v${VER}/da-tools-image-v${VER}.tar.gz" | docker load
# 印出: Loaded image: ghcr.io/vencil/da-tools:v0.0.0-dev

# 5. 重新 tag 到內網 registry（選用）
docker tag "ghcr.io/vencil/da-tools:v${VER}" "internal-registry.corp/da-tools:v${VER}"
docker push "internal-registry.corp/da-tools:v${VER}"
```

不用 Docker 時，改把路徑 B 的檔案與 `SHA256SUMS` 帶進去即可，但裡面沒有遷移工具。

---

## 驗證檔案

每個 Release 提供：

| Asset | 內容 |
|---|---|
| `SHA256SUMS` | Release 上其他每個檔的 hash：binary archive、air-gapped image tar、SBOM |
| `SHA256SUMS.sigstore.json` | `SHA256SUMS` 的簽章，見下一節 |
| `release.json` | 這一版的版號、commit，與每個映像、chart 的 digest |

`tools/v2.9.0` 及更早的 `SHA256SUMS` 只列 binary；image tar 的 hash 在 `da-tools-image-v<X.Y.Z>.tar.gz.sha256`。

## Signature Verification

每個 Release 都附 **cosign keyless 簽章**（[sigstore](https://www.sigstore.dev/)）與 **SBOM**（SPDX、CycloneDX 兩種格式）。簽章證明檔案是我方 GitHub Actions release workflow 在 main 上產出的，不只是「沒被改過」。

簽章只有一份：簽的是 `SHA256SUMS`，而它列出 Release 上其他每個檔的 hash。Docker image 另外簽在 registry 上。

**要求**：[cosign v3](https://docs.sigstore.dev/cosign/installation/)（v2.6.3 以上也可以）。

### Quick verification（推薦，用附的腳本）

```bash
curl -fsSLo verify_release.sh \
    https://raw.githubusercontent.com/vencil/Dynamic-Alerting-Integrations/main/scripts/tools/dx/verify_release.sh
chmod +x verify_release.sh

TAG=v0.0.0-dev; VER=${TAG##*v}

# 單一 binary archive
./verify_release.sh --tag "$TAG" --artefact da-parser-linux-amd64.tar.gz

# air-gapped image tar
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.tar.gz"

# SBOM（CycloneDX 格式）
./verify_release.sh --tag "$TAG" --artefact "da-tools-image-v${VER}.cyclonedx.json"
```

腳本下載檔案，驗 `SHA256SUMS` 的簽章（簽章身分須為我方 release.yaml 在 main 上的執行），比對檔案的 hash，再確認已簽章的 `release.json` 寫的就是這個 tag。最後一步不能省：每一版的簽章身分都相同，少了它，舊版的檔案也會通過。`tools/v2.9.0` 及更早是每個檔各自一組 `.sig` + `.cert`，同一個指令也能驗。

### Manual verification（適合 CI，不依賴附的腳本）

**下載的檔案**：

```bash
TAG=v<X.Y.Z>
ARTEFACT=da-parser-linux-amd64.tar.gz
URL=https://github.com/vencil/Dynamic-Alerting-Integrations/releases/download/$TAG

for f in "$ARTEFACT" release.json SHA256SUMS SHA256SUMS.sigstore.json; do curl -fsSLO "$URL/$f"; done

# 簽章身分是我方 release workflow；對不上 = 不是我方簽的。
# 簽章通過才比對檔案與 release.json，再確認 release.json 寫的是這個 tag
# （簽章身分不含版號）。任一步失敗，或清單沒列這個檔，結束碼都是非零
cosign verify-blob \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --bundle SHA256SUMS.sigstore.json \
    SHA256SUMS && \
awk -v f="$ARTEFACT" '$2 == f || $2 == "release.json"' SHA256SUMS > want.txt && \
[ "$(wc -l < want.txt)" -eq 2 ] && sha256sum --check want.txt && \
grep -qF "\"version\": \"${TAG#v}\"" release.json
```

`tools/v2.9.0` 及更早沒有 `SHA256SUMS.sigstore.json`，改下載該檔自己的 `.sig` 與 `.cert`：

```bash
cosign verify-blob \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/tags/$TAG" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --signature "${ARTEFACT}.sig" --certificate "${ARTEFACT}.cert" \
    "$ARTEFACT"
```

**Docker image**：

```bash
IMG=ghcr.io/vencil/da-tools@sha256:<digest>   # digest 抄自驗過的 release.json

cosign verify \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    "$IMG"
```

### SBOM（Software Bill of Materials）

每個 Release 附帶 Docker image 的 SBOM 兩種格式：

| Asset | 格式 | 適用對象 |
|---|---|---|
| `da-tools-image-v<X.Y.Z>.spdx.json` | SPDX (Linux Foundation 標準) | 一般企業 vulnerability scanning，FedRAMP / NIST workflows |
| `da-tools-image-v<X.Y.Z>.cyclonedx.json` | CycloneDX (OWASP) | 開源 supply chain tools 偏好（Dependency-Track, OWASP Defect Dojo, etc.）|

兩個 SBOM 都列在簽過的 `SHA256SUMS` 裡，驗法同上。

### Air-gapped 環境驗章

簽章檔 `SHA256SUMS.sigstore.json` 已含憑證與透明度紀錄的證明，離線驗章只另外需要 sigstore 的信任根。在能聯外的機器先產一份，跟檔案一起帶進去：

```bash
# 能聯外的機器（這一步需要 cosign v3）
cosign trusted-root create --with-default-services --out trusted_root.json

# air-gapped 環境（TAG 為該 Release 的 tag，ARTEFACT 為要驗的檔名；release.json 也要帶進去）
cosign verify-blob --trusted-root trusted_root.json \
    --certificate-identity \
        "https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --bundle SHA256SUMS.sigstore.json \
    SHA256SUMS && \
awk -v f="$ARTEFACT" '$2 == f || $2 == "release.json"' SHA256SUMS > want.txt && \
[ "$(wc -l < want.txt)" -eq 2 ] && sha256sum --check want.txt && \
grep -qF "\"version\": \"${TAG#v}\"" release.json
```

信任根會隨 sigstore 換金鑰而更新，每次匯入新 Release 時重新產一份。

`tools/v2.9.0` 及更早沒有這個簽章檔，逐檔的 `.sig` 與 `.cert` 不含透明度紀錄的證明，驗章時要連網查詢，不能照上面離線驗。請在能聯外的機器驗完再搬進去。

資安團隊要求 GPG、Authenticode 等其他簽章方式時，請[開 issue](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/new?template=signing-request.md)告知。
