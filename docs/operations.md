# Platform operations

## Deploy workspace-r

You need a Kubernetes cluster and an OpenID Connect gateway that can route
traffic to the API.

1. Install [Provider Storage](https://github.com/versioneer-tech/provider-storage)
   for buckets, [Provider Datalab](https://github.com/versioneer-tech/provider-datalab)
   for workspace services, or both. Follow the [provider configuration](#provider-configuration)
   and [cluster access](#cluster-access) requirements below.
2. Deploy the [workspace-r release image](https://github.com/versioneer-tech/workspace-r/pkgs/container/workspace-r)
   by digest with a Kubernetes ServiceAccount or a mounted kubeconfig. The
   container listens on port 8181. Set `UI_MODE=ui` to serve the web UI.
3. Restrict access to a TLS-enabled OpenID Connect gateway. Use `AUTH_MODE=gateway`,
   configure the [identity provider](#identity-provider-and-proxy-dependencies),
   and follow the [security requirements](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#deployment-boundary).
4. Check [provider readiness](#provider-readiness) and verify [client access](#check-access).

To build a local image with the API and UI, run this from the repository root.

```bash
docker build --pull --build-arg VERSION=0.0.0+local -t workspace-r .
```

### Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `PREFIX_FOR_NAME` | Empty | Prefix for workspace resource names. |
| `DISABLE_STORAGE` | `false` | Hide Storage features without deleting resources. |
| `DISABLE_DATALAB` | `false` | Hide Datalab features without deleting resources. |
| `STORES` | `postgres,valkey` | Enabled store types. An empty value disables stores. Unknown values stop startup. |
| `USE_VCLUSTER` | `false` | Add an initial `vc0` instance when creating a Datalab. |
| `UI_MODE` | `no` | Set to `ui` to serve the web UI. |
| `FRONTEND_URL` | `/ui/management` | Built UI path or development server URL. |
| `AUTH_MODE` | `gateway` | Use gateway authentication. Set to `no` only for local development. |
| `AUTH_AUDIENCE` | `workspace-api` | Required audience in incoming tokens. |
| `AUTH_DEBUG` | `false` | Log role summaries for authentication checks. |
| `OAUTH_TIMEOUT_SECONDS` | `10` | Timeout for each discovery or JWKS request when validating S3 export tokens. |

## Provider configuration

| Provider | Kubernetes resource |
| --- | --- |
| Provider Storage | `Storage`, `versioneer.at/v1` |
| Provider Datalab | `Datalab`, `versioneer.at/v1` |

Install the operators required by each enabled provider. The provider must
serve the resource listed above. Use `apiextensions.crossplane.io/v1` for
the Composition and set `spec.compositeTypeRef` to the listed kind and API
version. The dashboard hides features for missing or disabled providers.

### Workspace environments

Configuration overrides use `storages.versioneer.at/name` for Storage and
`datalabs.versioneer.at/name` for Datalab. Both labels can be present; their
values do not filter choices. The API sets `spec.environmentName`, validates
both provider choices before creation, and limits override names to 63 characters.

Providers merge `default`, composition, selected override, and workspace-named
configs in that order. Later values replace earlier ones; nested maps keep
other fields and missing configs are skipped. The provider must support
`spec.environmentName`. CloudFerro also needs the project and
`storage.providerConfigName`. See [workspace creation](workspace-management.md#create-a-workspace).

### Cluster access

Deploy the API in the namespace that contains the Storage and Datalab
resources. The API reads the namespace from the mounted ServiceAccount
namespace file. Without this file it uses `workspace`, even when the
kubeconfig context selects another namespace.

The API ServiceAccount needs these permissions:

| Resource | Scope | Verbs |
| --- | --- | --- |
| Storage and Datalab resources | API namespace | `get`, `list`, `create`, `patch`, `delete` |
| Referenced Secrets | Each published reference's namespace | `get` |
| EnvironmentConfigs and Compositions in `apiextensions.crossplane.io` | Cluster | `get`, `list` |
| `objects.kubernetes.m.crossplane.io` | Datalab namespace | `get`, `list` |
| Pods | Datalab host namespace | `list` |
| MutatingAdmissionPolicies and MutatingAdmissionPolicyBindings in `admissionregistration.k8s.io` | Cluster | `get` |

The last three rows support volume cleanup checks; the provider owns those resources.

### Volume binding cleanup

Datalab resource versions reject concurrent binding changes. Removed bindings
stay reserved in `workspace-api.versioneer.at/volume-binding-removals` until a
successful rebind clears them. Preserve this annotation in direct edits.

Rebinding needs a successful `Synced` condition for the current generation,
no old binding Objects or mount policies, and no host Pods using the published
PVC. Missing status or failed reads keep the reservation. Check reconciliation,
remaining consumers, and the RBAC above when blocked. See the
[volume guide](workspace-management.md#volumes) for removal and storage limits.

### Identity provider and proxy dependencies

Enable device authorization, service accounts, and standard token exchange on
the confidential workspace client. Grant both human groups and the service
account the vcluster profile roles, including cluster-admin, and the private S3
export roles. Both human roles can read the shared client secret, which permits
issuance for any assigned service-account profile. Give agents only selected
access tokens and keep human roles off the service account. See
[human and agent access](workspace-tokens.md).

Use optional scopes for each profile and `<workspace>:ws_api` for general service
credentials. Default scopes and `:interactive` must not add these roles. Omit
human roles from agent tokens. Enforce roles, scopes, and audiences at issuance;
a client policy is needed to limit exchange to source-token scopes.
Set the API audience in `data.iam.extraAudiences`; the provider adds the workspace
audience. Each must name an enabled client in the workspace realm.

Set token and session limits in Keycloak. Keep **Allow exchange token expiration
after subject token expiration** off and
`allowRefreshTokenInStandardTokenExchange: NO`. Keep renewal credentials with
the human or trusted issuer. Use online sessions to end renewal on logout.
Offline grants can survive logout. The vcluster helper requests `offline_access`
by default. The [S3 helper](workspace-management.md#private-export-login) requests
`openid` and the selected export scope.
See [Keycloak offline access](https://www.keycloak.org/docs/latest/server_admin/index.html#_offline-access).

Local JWT checks can accept issued tokens after logout, grant removal, or
revocation. Immediate rejection needs checks on every access path; source does
not establish this. Static service credentials need separate revocation or
rotation. See [token revocation](https://www.rfc-editor.org/rfc/rfc7009.html#section-3).

Declare S3 exports in `spec.s3.exports` and configure S3 routing. Find the
named export in `status.exports`. For S3 access, check `s3.ready`,
`s3.endpointUrl`, and the virtual bucket name. Private exports also need
`s3.signingId` and a ready OAuth2 client for the workspace. The AWS CLI
download requires HTTPS for both the S3 endpoint and the private export's
issuer. For browser and catalog links, check `http.ready` on the same entry.
See [S3 export fields](permissions.md#s3-exports).

Do not add anonymous login exceptions or log tokens or credential responses.
Published kubeconfigs are returned unchanged. After provider or API changes,
verify token claims, selected profiles, expiry, logout, revocation, and service
access; source does not prove deployed enforcement.

## Provider readiness

Use `GET /probe` for a process health check. Through the gateway, use
`GET /status` to check which providers are enabled in the API configuration.
An enabled provider can still be missing or unavailable. Use `GET /workspaces`
with a member account and check the selected workspace and service for
published readiness. If workspace creation is missing an option, check the
installed API versions, Composition references, and
[EnvironmentConfig labels](#workspace-environments).

## Check access

Use a workspace member account to check dashboard access, then test a token
with only one selected profile. Compare its audience and roles with the
[permission reference](permissions.md); do not record the token itself.
For virtual clusters, check both credential retrieval and a kubectl request.
For stores or S3, make a client request from the user's network. Credential
retrieval alone does not check routing, TLS, or service authorization.

## Diagnose failures

| Symptom | Check |
| --- | --- |
| Workspace or management controls are missing | Installed provider, workspace role, and enabled features. |
| A service stays unready or a saved change does not appear | Current resource generation, provider reconciliation conditions/events, and published status. Check dependent operators and services before retrying. |
| A connection is missing required credentials | Its [resolution error](permissions.md#connection-errors), Secret reference, and API read permission. |
| kubectl cannot authenticate | Selected profile role, token audience/expiry, and the helper's credential files. |
| kubectl returns `Forbidden` | The token's profile role and virtual cluster RoleBinding or ClusterRoleBinding. |
| A service connection times out | Published endpoint, DNS, route, and network policy from the client network. |
| TLS or service login fails | Published CA/server name, token expiry, and current service credentials. Preserve TLS checks; check rotation with the service operator. |
| A removed volume binding stays reserved | [Binding cleanup](#volume-binding-cleanup), host consumers, and API read permissions. |

Users report the service/profile name and error; workspace admins check membership
and requested resources. Platform operators check providers, identity policy,
Secret references, and networking with the required host access. Confirm recovery
with the same client request from the affected network. Keep conditions and error
messages; exclude credentials, kubeconfigs, and authorization headers.
