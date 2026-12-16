# Platform operations

Use [README deployment instructions](https://github.com/versioneer-tech/workspace-r/blob/main/README.md#deployment)
and the [security requirements](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#deployment-boundary)
for setup. This guide covers operation of an installed platform.

## Provider readiness

Check `GET /status` for configuration switches. It does not check provider
discovery or service readiness. Check the selected workspace and service's
published readiness.

Storage and Datalab can run independently. Missing or disabled providers hide
their features. For workspace creation choices, check the installed API versions,
Composition references, and EnvironmentConfig labels against
[provider configuration](#provider-configuration).

## Provider configuration

| Provider | Kubernetes resource |
| --- | --- |
| Provider Storage | `Storage`, `versioneer.at/v1` |
| Provider Datalab | `Datalab`, `versioneer.at/v1` |

Install each provider's backing operators. Its CRD and Compositions must use
the listed API version. `GET /status` reports configuration switches, not
provider discovery or compatibility.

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

The API ServiceAccount needs these permissions:

| Resource | Scope | Verbs |
| --- | --- | --- |
| Storage and Datalab resources | Managed namespaces | `get`, `list`, `create`, `patch`, `delete` |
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
account all vcluster profiles, including cluster-admin, and S3 exports. Both human roles can read the
shared client secret; it permits issuance for any assigned service-account
profile. Give agents only selected access tokens and keep human roles off the
service account. See [human and agent access](workspace-tokens.md).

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
Offline grants can survive it; the provider device helper requests `offline_access`.
See [Keycloak offline access](https://www.keycloak.org/docs/latest/server_admin/index.html#_offline-access).

Local JWT checks can accept issued tokens after logout, grant removal, or
revocation. Immediate rejection needs checks on every access path; source does
not establish this. Static service credentials need separate revocation or
rotation. See [token revocation](https://www.rfc-editor.org/rfc/rfc7009.html#section-3).

Declare S3 exports in `spec.s3.exports` and configure S3 routing. The provider
must publish ready `status.s3` endpoints and profiles with the declared name,
role, scope, signing identifier, and virtual bucket. See
[S3 export fields](permissions.md#s3-exports).

Do not add anonymous login exceptions or log tokens or credential responses.
Published kubeconfigs are returned unchanged. After provider or API changes,
verify token claims, selected profiles, expiry, logout, revocation, and service
access; source does not prove deployed enforcement.

## Check access

Use a workspace member account to check dashboard access, then test a token
with only one selected profile. Compare its audience and roles with the
[permission reference](permissions.md); do not record the token itself.
For virtual clusters, check both credential retrieval and a kubectl request.
For stores or S3, make a client request from the user's network. Credential
retrieval alone does not check routing, TLS, or service authorization.

The [identity and proxy requirements](#identity-provider-and-proxy-dependencies)
cover scope grants, token lifetimes, and revocation limits. Provider source
configuration does not prove that the deployed gateway and Keycloak enforce it.

## Diagnose failures

| Symptom | Check |
| --- | --- |
| Workspace or management controls are missing | Installed provider, workspace role, and enabled features. |
| A service stays unready or a saved change does not appear | Current resource generation, provider reconciliation conditions/events, and published status. Check dependent operators and services before retrying. |
| A connection has no credentials | Its [resolution error](permissions.md#connection-errors), Secret reference, and API read permission. |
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
