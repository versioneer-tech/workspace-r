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
[provider configuration](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#provider-configuration).

## Check access

Use a workspace member account to check dashboard access, then test a token
with only one selected profile. Compare its audience and roles with the
[permission reference](permissions.md); do not record the token itself.
For virtual clusters, check both credential retrieval and a kubectl request.
For stores or S3, make a client request from the user's network. Credential
retrieval alone does not check routing, TLS, or service authorization.

The [identity and proxy requirements](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#identity-provider-and-proxy-dependencies)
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
| A removed volume binding stays reserved | [Binding cleanup](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#volume-binding-cleanup), host consumers, and API read permissions. |

Users report the service/profile name and error; workspace admins check membership
and requested resources. Platform operators check providers, identity policy,
Secret references, and networking with the required host access. Confirm recovery
with the same client request from the affected network. Keep conditions and error
messages; exclude credentials, kubeconfigs, and authorization headers.
