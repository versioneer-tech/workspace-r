# Platform operations

<!-- markdownlint-disable-next-line MD033 -->
<a id="deploy-workspace-r"></a>

## Deploy workspaceR

1. In your Kubernetes cluster, install [Provider Storage](https://github.com/versioneer-tech/provider-storage)
   for buckets, [Provider Datalab](https://github.com/versioneer-tech/provider-datalab)
   for workspace services, or both.
   Check the [provider configuration](#provider-configuration).
2. Grant the API [cluster access](#cluster-access) with a ServiceAccount
   or mounted kubeconfig.
3. Deploy the [release image](https://github.com/versioneer-tech/workspace-r/pkgs/container/workspace-r)
   by digest. It listens on port 8181. Set `UI_MODE=ui` to serve the dashboard.
4. Route requests through the [OpenID Connect gateway](#identity-provider-and-proxy-dependencies)
   over TLS. Block direct access to the API.
5. Check [provider readiness](#provider-readiness).
6. On a new platform, assign the `admin` role on the `workspace-api` client
   to an operator in Keycloak. Sign in as that operator and
   [create the first workspace](workspace-management.md#create-a-workspace).
7. [Test access](#check-access) as a workspace member from a user's network.

### Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `UI_MODE` | `no` | Set to `ui` to serve the landing page at `/` and the dashboard at `/workspaces`. |
| `FRONTEND_URL` | `/ui/management` | Built UI path or development server URL. |
| `AUTH_MODE` | `gateway` | Set to `no` only for local development. |
| `GATEWAY_LOGOUT_URL` | Unset | Same-origin gateway logout path with an optional query string. Enables **Log out** in the profile menu in gateway mode. |
| `AUTH_AUDIENCE` | `workspace-api` | Required API audience in incoming tokens. |
| `AUTH_DEBUG` | `false` | Log permission summaries. |
| `OAUTH_TIMEOUT_SECONDS` | `10` | Timeout per S3 export discovery or signing key request. |
| `PREFIX_FOR_NAME` | Empty | Prefix for workspace names. |
| `DISABLE_STORAGE` | `false` | Hide Storage features without deleting resources. |
| `DISABLE_DATALAB` | `false` | Hide Datalab features without deleting resources. |
| `STORES` | `postgres,valkey` | Empty disables stores. Unknown types prevent startup. |
| `USE_VCLUSTER` | `false` | Create `vc0` with each new Datalab. |

## Provider configuration

Install each provider's required operators. The dashboard hides features
for missing or disabled providers.

For each Crossplane Composition, use `apiextensions.crossplane.io/v1`.
Set `spec.compositeTypeRef.apiVersion` to `versioneer.at/v1` and
`spec.compositeTypeRef.kind` to `Storage` or `Datalab`.

### Workspace environments

To offer an EnvironmentConfig under **Configuration** when an admin
[creates a workspace](workspace-management.md#create-a-workspace), add
one or both labels. The API checks only that the label exists.

| Provider | Label |
| --- | --- |
| Storage | `storages.versioneer.at/name` |
| Datalab | `datalabs.versioneer.at/name` |

The API validates both choices before creation. Overrides need provider
support for `spec.environmentName` and names of up to 63 characters.
CloudFerro also needs the project and `storage.providerConfigName`.

Providers merge `default`, composition, override, and workspace configurations
in that order. They skip missing configurations. Later values replace earlier
ones and preserve other nested fields.

### Cluster access

Run the API in the namespace that holds the Storage and Datalab resources.
It reads the namespace from the mounted ServiceAccount file. If the file
is missing, the API uses `workspace` regardless of the kubeconfig context.

| Resource | Scope | Verbs |
| --- | --- | --- |
| Storage and Datalab resources | API namespace | `get`, `list`, `create`, `patch`, `delete` |
| Referenced Secrets | Namespace in each reference | `get` |
| EnvironmentConfigs and Compositions in `apiextensions.crossplane.io` | Cluster | `get`, `list` |

The API needs three more permissions to check [volume cleanup](#volume-binding-cleanup).

- `get` and `list` `objects.kubernetes.m.crossplane.io` in the Datalab namespace.
- `list` Pods in the Datalab host namespace.
- `get` cluster-wide MutatingAdmissionPolicies and MutatingAdmissionPolicyBindings
  in `admissionregistration.k8s.io`.

### Identity provider and proxy dependencies

Use `AUTH_MODE=gateway`. Require the gateway to [validate tokens](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#deployment-boundary).
Keep workspace routes authenticated and exclude tokens and credentials from logs.

To show the landing page before sign-in, configure the gateway to allow
anonymous `GET` requests to the exact paths `/`, `/ui/logo.svg`, `/ui/icons/favicon.ico`,
`/ui/icons/versioneer.svg`, and `/ui/icons/eox.svg`. **Continue** opens
`/workspaces`, where the gateway starts sign-in if needed.

To enable logout, set `GATEWAY_LOGOUT_URL` to the gateway's browser logout
endpoint. Configure the gateway to clear its session cookies and end the
Keycloak browser session. Register the public landing URL as an allowed
post-logout redirect so logout returns the browser to `/`.

For the confidential workspace client in Keycloak, enable device authorization,
service accounts, and standard token exchange.

- Set the API audience in `data.iam.extraAudiences`. Datalab adds the workspace
  audience. Both must identify enabled clients in the same realm.
- Grant the member group, admin group, and service account the virtual
  cluster profile roles (including cluster-admin) and private export roles.
  Keep `ws_access` and `ws_admin` off the service account.
- Make the profile scopes and `<workspace>:ws_api` optional. Exclude their
  roles from default scopes and `:interactive`. Use a client policy to
  limit exchange to the original token's scopes.

Both workspace groups can read the client secret and use it to request any
profile granted to the service account. Give agents only [scoped access tokens](workspace-tokens.md#agent-access).

#### Session limits

Set token and session lifetimes in Keycloak. Leave **Allow exchange token
expiration after subject token expiration** off and set
`allowRefreshTokenInStandardTokenExchange` to `NO`.

Use online sessions to end renewal on logout. The S3 browser login uses an
online session. The virtual cluster helper requests
[`offline_access`](https://www.keycloak.org/docs/latest/server_admin/index.html#_offline-access)
by default. Offline sessions can survive logout.

For [immediate revocation](https://www.rfc-editor.org/rfc/rfc7009.html#section-3),
every service must check for revoked tokens. Local signature checks alone
can accept them until expiry. Rotate static credentials separately.

#### S3 exports

Configure S3 routing and declare exports in `spec.s3.exports`. Check the
matching entry in `status.exports`.

| Service | Required settings |
| --- | --- |
| Browser or STAC catalog | `http.ready` and the corresponding link. |
| AWS CLI | `s3.ready`, an HTTPS `s3.endpointUrl`, and `s3.bucket` matching the export name. Private exports also need `s3.signingId`. |
| Private export credentials through the API | A ready workspace client in `status.oauth2` and the [required roles and audiences](permissions.md#s3-exports). |

For [private export login](workspace-management.md#private-export-login),
configure a separate public Keycloak client for device authorization, S256
PKCE, and the optional `s3_exports` scope. Set `issuerURL` (HTTPS),
`exportLoginClientId`, and `s3ExportsScopeRef.name` under `data.iam` in a
labeled Datalab EnvironmentConfig. If several clients or realms are listed,
the user's issuer must match exactly one login client. See the
[provider setup](https://provider-datalab.versioneer.at/latest/how-to-guides/installation/#shared-s3-export-scope).

## Provider readiness

| Request | What it tells you |
| --- | --- |
| `GET /probe` | The API process responds. |
| `GET /status` through the gateway | Which providers the API enables, even if they are unavailable. |
| `GET /workspaces` as a member | Which workspaces the account can see. Open one to check service readiness. |

## Check access

After deployment or a provider or API change, test from a user's network.

1. Open the dashboard as a member.
2. Test a token for one profile. Check its [roles and audiences](permissions.md)
   and its expiry.
3. Retrieve the connection and try a read with kubectl, a database client,
   or the AWS CLI. This checks routing, TLS, and service permissions.
4. Check that logout stops online session renewal. If the service checks
   revocation, verify that it rejects a revoked token before expiry. See
   [session limits](#session-limits) for offline sessions and local token checks.

## Diagnose failures

| Symptom | What to check |
| --- | --- |
| Missing workspace or **Management** menu | Workspace role, installed providers, and enabled features. |
| Missing creation option | Composition target and [EnvironmentConfig labels](#workspace-environments). |
| Service never becomes ready or a change is missing | Resource generation, conditions, events, provider status, and dependent operators. |
| Missing credentials | [Connection error](permissions.md#connection-errors), Secret reference, and API read access. |
| Export config download fails | [S3 login settings](#s3-exports). Check for a missing client on `404` or an ambiguous issuer match on `409`. |
| kubectl login fails | Profile role, token audience and expiry, and helper input files. |
| kubectl returns `Forbidden` | Profile role and virtual cluster RoleBinding or ClusterRoleBinding. |
| Connection times out | Endpoint, DNS, route, and network policy from the client network. |
| TLS or service login fails | CA, server name, token expiry, and credential rotation. Keep certificate checks enabled. |
| Volume stays reserved | [Binding cleanup](#volume-binding-cleanup), host Pods, and API read access. |

Ask for the service or profile name and error message. Exclude credentials,
kubeconfigs, and authorization headers. Repeat the failed request from the
same network to confirm the fix.

### Volume binding cleanup

The API checks the Datalab resource version to reject concurrent changes.
Preserve the `workspace-api.versioneer.at/volume-binding-removals` annotation
when editing a Datalab directly. A successful rebind clears the reservation.

If a [volume](workspace-management.md#volumes) stays unavailable, check that
the current generation has `Synced=True`, the old binding Objects and mount
policies are gone, and no host Pod uses the published PVC. Missing status
or failed [cluster reads](#cluster-access) also block rebinding.
