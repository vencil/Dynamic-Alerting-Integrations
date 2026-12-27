# da-portal chart

> 中文：[README.md](README.md)

Serves the interactive tools as static pages: no login, no API, nothing forwarded. For environments that only need the offline tools, or are cut off from the network.

⚠️ **For login and tenant management install [`tenant-api`](../tenant-api/README.en.md) instead.** Its pod already carries the same UI. In this chart, tools that need the API show an offline notice.

Every value: [VALUES.md](VALUES.md).

## Install

```bash
helm install da-portal oci://ghcr.io/vencil/charts/da-portal --version 0.0.0-dev -n monitoring
kubectl -n monitoring port-forward svc/da-portal 8080:80
```

For `--version`, use a version from [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases); one ending in `-dev` is the placeholder in the source tree and cannot be installed.

⚠️ v2.9.0 did not publish this chart. Until the next release, clone this repo, use `./helm/da-portal` instead, [build the image yourself](../../components/da-portal/README.md#自己-build), push it to a registry the cluster can pull from, and point `image.repository` and `image.tag` at it. The chart in the repo cannot run the v2.9.0 image: nginx refuses to start. <!-- image-caveat: v2.9.0 -->

Open `http://localhost:8080/`. To expose it permanently, add your own Ingress or LoadBalancer and list that controller's namespace in `networkPolicy.allowedNamespaces`.

## Use your own data

`.json`, `.yaml` and `.yml` files in a ConfigMap replace the image's files of the same name directly under `/assets/`; the rest still come from the image. Other formats (CSS, for example) and files in subdirectories cannot be replaced.

```bash
kubectl -n monitoring create configmap da-portal-custom --from-file=platform-data.json
helm upgrade --install da-portal oci://ghcr.io/vencil/charts/da-portal --version 0.0.0-dev -n monitoring \
  --set customData.enabled=true --set customData.configMapName=da-portal-custom
```

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Tools show demo data or an offline notice | Expected: this chart has no API |
| Cannot connect | The caller's namespace is not in `networkPolicy.allowedNamespaces` |
| A new ConfigMap changes nothing | File names must match the ones under `/assets/`, and only `.json`, `.yaml` and `.yml` count |
| `helm upgrade` says a value does not exist | The login-related values of older versions (`oauth2Proxy`, `ingress`, …) are gone; use `tenant-api` |
