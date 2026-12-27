# tenant-api chart

> 中文：[README.md](README.md)

Deploys tenant-api with its login and management UI. All external traffic goes through oauth2-proxy before it reaches the API.

- **Install steps**: [platform engineer guide](../../docs/getting-started/for-platform-engineers.en.md#deploy-tenant-api--da-portal-tenant-manager)
- **Every value**: [VALUES.md](VALUES.md)
- **Who may read and write**: [RBAC](../../components/tenant-api/RBAC.md) (Chinese)
- **Backup, restore, enabling federation**: [OPERATIONS](../../components/tenant-api/OPERATIONS.md) (Chinese)

## Before you install

- ⛔ **Until the chart is released, an install from the repo needs four images set by you**: the chart in the repo carries only a placeholder version, so its default images cannot be pulled. Build [tenant-api](../../components/tenant-api/README.md#開發), [da-tools](../../components/da-tools/README.md), recipe-preview and the [portal](../../components/da-portal/README.md#自己-build), and point `image`, `generator.image`, `recipePreview.image` and `portal.image` at them (or set `recipePreview.enabled: false`). The portal cannot be the v2.9.0 image: nginx refuses to start. <!-- image-caveat: v2.9.0 -->
- **`writeBack.mode` is required**; without it the render fails. Use `pr-github` or `pr-gitlab` in production. With `direct`, a write stays in the pod and never reaches the exporter.
- **Create an OAuth app with your identity provider first**, and replace the values in `oauth2-proxy-secrets`: the chart creates placeholders.
- **Exactly one replica**: tenant-api keeps commits in order by being the only writer.
- **The NetworkPolicy cannot be turned off**; doing so fails the render.
- **Not every misspelled key is caught**: at the top level and in blocks such as `writeBack`, `rbac`, `oauth2Proxy` and `confDir` it fails the install; inside others, such as `tenantApi`, `ingress` and `resources`, it is ignored (`values.schema.json` has the exact scope).

## Values you are most likely to change

| Key | When |
|---|---|
| `gitRepoUrl` | The Git repo holding conf.d; required in the PR modes, as an `https://` URL |
| `confDir.configSubdir` | Required when the config is in a subdirectory of the repo; `conf.d` for a repo made by `da-tools init` |
| `writeBack.mode`, `writeBack.token` | How writes are delivered, and the Secret holding the token |
| `oauth2Proxy.provider`, `oauth2Proxy.redirectUrl` | Your identity provider and address |
| `rbac` | Groups and their permissions |
| `ingress` | Make it reachable from a browser |
| `tenantApi.prometheusUrl` | Look up metrics and preview custom alerts in the UI |
| `federation.enabled` | Let tenants pull their own metrics back |

## What runs in the pod

| Container | What it does |
|---|---|
| `oauth2-proxy` | Logs users in and passes their identity on; the only way in for a browser |
| `tenant-api` | The API; takes API requests only on a socket inside the pod |
| portal | The management UI's static files |
| generator | Checks the whole conf.d before every write |
| recipe-preview | Tells whether a custom alert would fire; can be turned off (`recipePreview.enabled`) |
