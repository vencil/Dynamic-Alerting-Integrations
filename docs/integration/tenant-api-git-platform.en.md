---
title: "Sign In with GitHub or GitLab, and Write Changes Back to Git"
tags: [integration, tenant-api, github, gitlab, sso, gitops]
audience: [platform-engineer, sre]
version: v2.9.0
lang: en
---

# Sign In with GitHub or GitLab, and Write Changes Back to Git

> **Language / 語言：** [中文](./tenant-api-git-platform.md) | **English (Current)**

For the platform engineer installing tenant-api (the management UI and its API). tenant-api meets your Git platform in two unrelated places:

| Where | What it does | Credential |
|---|---|---|
| Sign-in | Users sign in with their GitHub or GitLab account; the groups of that account decide which tenants they can see and change | OAuth application |
| Write-back | Saving in the UI opens a PR (an MR on GitLab); the change takes effect once it is reviewed and merged | Access token |

The two can use different platforms, for example GitLab for sign-in and GitHub for write-back.

This page follows the tenant-api chart in the repo, which is not released yet; the released 2.9.8 lacks the parameters used here. Until it is released, install `./helm/tenant-api` from the repo instead (without `--version`) and supply the images yourself; the [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.en.md) says how. <!-- image-caveat: v2.9.0 -->

## Before you start

- A Git repo holding `conf.d/`, with an `https://` URL. It must not use git-lfs or git-crypt, or tenant-api refuses to start.
- The URL of the UI, `https://portal.example.com` below, with TLS: the sign-in cookie is only sent over HTTPS.
- A self-hosted Git platform needs a TLS certificate from a public CA. The chart has no parameter for mounting a private one.

## 1. Set up sign-in

### With GitLab (gitlab.com or self-hosted; the free tier is enough)

Create an application in GitLab. Under a group is best (the group's **Settings → Applications**): it does not disappear with someone's personal account.

- **Redirect URI**: `https://portal.example.com/oauth2/callback`
- **Scopes**: `openid`, `profile`, `email`

Note the Application ID and Secret, then set the values:

```yaml
oauth2Proxy:
  provider: gitlab
  clientID: "APPLICATION_ID"
  oidcIssuerUrl: "https://gitlab.example.com"   # gitlab.com: https://gitlab.com
  scope: "openid profile email"
  redirectUrl: "https://portal.example.com/oauth2/callback"
  createSecret: false
  gitlabGroups: ["acme/sre", "acme/dba"]   # optional: only members of these groups can sign in
```

### With GitHub (github.com only)

Create an app under **Settings → Developer settings → OAuth apps** in GitHub, with `https://portal.example.com/oauth2/callback` as the **Authorization callback URL**, then set the values:

```yaml
oauth2Proxy:
  provider: github
  clientID: "CLIENT_ID"
  redirectUrl: "https://portal.example.com/oauth2/callback"
  createSecret: false
```

If your organization restricts third-party OAuth apps, an organization owner has to approve this one, or memberships cannot be read. The chart has no sign-in parameters for GitHub Enterprise Server; it still works for write-back.

### Store the credentials

`createSecret: false` means you create the Secret yourself; without it the chart creates one holding placeholder text.

```bash
kubectl create namespace tenant-api
kubectl -n tenant-api create secret generic oauth2-proxy-secrets \
  --from-literal=OAUTH2_PROXY_CLIENT_SECRET="$OAUTH_SECRET" \
  --from-literal=OAUTH2_PROXY_COOKIE_SECRET="$(openssl rand -hex 16)"
```

## 2. Assign permissions

Signing in does not grant anything. Someone no rule matches sees no tenants.

```yaml
rbac:
  _rbacYaml: |
    groups:
      - name: acme/platform-admins
        tenants: ["*"]
        permissions: [read, write, admin]
      - name: acme/dba
        tenants: ["orders", "billing-*"]
        permissions: [read, write]
```

`name` must equal the group name the platform sends, **character for character**:

| Sign-in platform | Written as | Example |
|---|---|---|
| GitLab | The group's full path, not its display name; members of a parent group count too | `acme/platform/oncall` |
| GitHub organization | The organization's login | `acme` |
| GitHub team | The organization's login, a colon, the team's slug | `acme:platform-admins` |

To limit a rule by environment, domain or organization, see [permissions](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md) (Chinese).

## 3. Set up write-back

Create a token first. It is used to clone, push and open PRs, so limit it to the repo holding the config:

| Platform | Which token | Permissions |
|---|---|---|
| GitHub | Fine-grained personal access token, for that repo only | Contents and Pull requests, both Read and write |
| GitLab | Project Access Token | Scope `api`, with a role that can push branches and open MRs |

On gitlab.com a Project Access Token needs a paid plan; on the free plan use a Personal Access Token (also scope `api`) of a dedicated account that is a member of the config repo only. Self-hosted GitLab has Project Access Tokens on any license. All of these expire, so replace them in time.

```bash
kubectl -n tenant-api create secret generic tenant-api-vcs --from-literal=token="$FORGE_TOKEN"
```

Write back to GitHub:

```yaml
gitRepoUrl: "https://github.com/acme/alerting-config.git"
confDir:
  configSubdir: conf.d
writeBack:
  mode: pr-github
  baseBranch: main
  github:
    repo: acme/alerting-config
    apiUrl: ""          # GitHub Enterprise Server: https://github.example.com/api/v3
  token:
    secretName: tenant-api-vcs
```

Write back to GitLab:

```yaml
gitRepoUrl: "https://gitlab.example.com/acme/alerting-config.git"
confDir:
  configSubdir: conf.d
writeBack:
  mode: pr-gitlab
  baseBranch: main
  gitlab:
    project: acme/alerting-config
    apiUrl: "https://gitlab.example.com"   # without /api/v4; leave empty for gitlab.com
  token:
    secretName: tenant-api-vcs
```

`confDir.configSubdir` is the config directory inside the repo; for a repo made by `da-tools init` it is `conf.d`. Remove that block only if the config files sit directly at the root of the repo.

tenant-api opens PRs and never merges them. After a merge, your deployment pipeline has to bring the config to the cluster: see [Manage config in Git and deploy it automatically](gitops-deployment.en.md).

> `writeBack.mode` has one more value, `direct`: changes stay inside the pod, are never pushed and never reach the cluster. It is for trying things out only, and also needs `writeBack.directAcknowledgeNotDelivered: true`.

## 4. Install and check

Turn on the Ingress so browsers can reach the UI. `portal-tls` is the Secret holding the TLS certificate; create it in the same namespace first:

```yaml
ingress:
  enabled: true
  className: nginx
  hosts:
    - host: portal.example.com
  tls:
    - hosts: [portal.example.com]
      secretName: portal-tls
```

Put all of the above into one `values.yaml` and install:

```bash
helm upgrade --install tenant-api oci://ghcr.io/vencil/charts/tenant-api --version 0.0.0-dev -n tenant-api -f values.yaml
```

Then check each of these:

1. Opening the UI sends you to the Git platform to sign in; afterwards you see the tenants you have access to.
2. Read the startup log. With an invalid token, a private repo stops the pod at `git-clone`; with a public repo the pod **starts anyway** and only logs a warning, so look for it:

    ```bash
    kubectl -n tenant-api logs deploy/tenant-api -c tenant-api | grep 'token validation failed'
    ```

    No output means the platform recognizes the token. Whether it may write to the repo is only shown by the next step.

3. Change a threshold in the UI and save. The repo should have a new PR touching only that tenant.

## How long removing someone's access takes

Groups are read at sign-in and kept in the sign-in cookie. After you remove someone from a group, their cookie still carries the old groups until it expires. The default is 7 days; to shorten it, add `cookieExpire` to the `oauth2Proxy` block from step 1 (do not write a second `oauth2Proxy`: the later one replaces the whole first one):

```yaml
oauth2Proxy:
  cookieExpire: "4h"
```

GitLab also has `cookieRefresh` (for example `1h`; it must be shorter than `cookieExpire`), which re-reads the groups periodically during a session. It also keeps pushing the cookie's expiry back, so if GitLab does not send new identity data on a refresh, the old groups stay valid **indefinitely**. Before using it, remove a test account from a group in staging, wait one `cookieRefresh`, and confirm the access is really gone. GitHub sign-in never re-reads groups; set only `cookieExpire`.

This is an accepted limitation; the reasoning is in [ADR-305](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.en.md).

## Upgrading from 2.9.8 or earlier

Older versions trust the groups a request claims: anything in the cluster that can reach port 8080 can claim any group. The new version only accepts identity from the sign-in component in the same pod, and no longer serves the API on 8080. The NetworkPolicy in the old chart only lets monitoring components in, but some network plugins accept a NetworkPolicy without enforcing it. Until you upgrade, try to connect from another pod and confirm it is really refused.

## Troubleshooting

| Symptom | Cause and what to do |
|---|---|
| The platform reports a redirect URI mismatch at sign-in | The URL in the application must equal `redirectUrl` character for character, including `https` and the trailing `/oauth2/callback` |
| You are asked to sign in again and again | The UI is not served over HTTPS, so the browser does not send the cookie. Add TLS; set `cookieSecure: false` only for testing |
| GitLab signs you in, then you land on an error page | The account's email is not verified in GitLab, and the sign-in component refuses it |
| No tenants after signing in | The group names do not match; see [step 2](#2-assign-permissions). `GET /api/v1/me` lists the groups you carry |
| `431` or `400` about a header being too large after signing in | The account is in too many groups. Raise the Ingress header limits; for ingress-nginx these are `large-client-header-buffers` and `proxy-buffer-size` |
| The pod does not start and `git-clone` fails | The token cannot read the repo, `gitRepoUrl` is wrong, or the certificate comes from a private CA |
| The log has `FATAL: TA_GITHUB_TOKEN is required` or `TA_GITLAB_TOKEN` | `token` in `tenant-api-vcs` is empty (with a private repo the pod stops at `git-clone` first) |
| Saving returns `403` with code `FORBIDDEN` | You may not write this tenant; see [step 2](#2-assign-permissions) |
| Saving returns `403` with code `FORGE_FORBIDDEN` | The token may not open PRs; see [step 3](#3-set-up-write-back) |
| Saving returns `503` with code `GIT_PUSH_FAILED` | The branch could not be pushed: the token is no longer valid or may not push branches, or the Git platform is unreachable |
| Saving returns `503` with code `FORGE_UNAVAILABLE` | The Git platform is slow or unreachable; try again later |
| Saving returns `503` with code `UPSTREAM_ERROR` | Usually opening the PR failed. Check `github.repo` or `gitlab.project` first; the details are in the `tenant-api` container's log |
| The PR is merged but the threshold did not change | Your pipeline does not watch the `baseBranch` branch, or has not finished; see [Check that it works](gitops-deployment.en.md#4-check-that-it-works) |
