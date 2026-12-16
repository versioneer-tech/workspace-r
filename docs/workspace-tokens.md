# Human and agent access

Sign in with your own account. For an agent, select your identity or the workspace
service account, choose the scopes it needs, and give it only the access token.
You need a ready connection, a reachable endpoint, and the required
[workspace or profile roles](permissions.md). Ask the workspace admin for
membership; ask the platform operator if a service is not ready or reachable.

## Human login

1. Open your workspace dashboard and download the built-in `cluster-admin`
   kubeconfig for the required virtual cluster. Its helper needs Python 3.
2. Expand the client row under **OAuth2** and copy its client secret to a private file
   containing only its value. Restrict its permissions to your account.
3. Run kubectl and approve the device login in your browser:

   ```bash
   chmod 600 /private/workspace-client-secret
   DATALAB_CLIENT_SECRET_FILE=/private/workspace-client-secret \
     kubectl --kubeconfig ./workspace.kubeconfig get namespaces
   ```

For namespace-only login, use a private copy of that kubeconfig. Replace the
permission after `--scope` with the assigned namespace scope, for example
`ws-alice:vclusters_vc0_demo`, and select namespace `demo` in kubectl. Keep the
server, CA, and helper. A downloaded namespace profile uses supplied-token
mode and does not start device login. See the
[provider login guide](https://github.com/versioneer-tech/provider-datalab/blob/main/docs/how-to-guides/vcluster.md#human-access)
for the scope-edit command and login cache details.

The client ID and secret identify the workspace client; browser approval
identifies you. Both human roles can read the secret; see
[permissions](permissions.md).

For other clients, read `<issuer>/.well-known/openid-configuration` and
authenticate the workspace client on both requests:

1. Request a device code at `device_authorization_endpoint` with
   `scope=openid <selected-scopes>`.
2. Poll `token_endpoint` with
   `grant_type=urn:ietf:params:oauth:grant-type:device_code` and the device code.
   Follow the returned polling interval and any `slow_down` response.

## Agent access

A human or trusted process issues the token. The agent can then work without
a browser or the shared client secret.

| Choice | How to issue the token | Identity seen by services |
| --- | --- | --- |
| Act with your identity | Exchange your human access token with selected scopes. | Your user account. |
| Act independently of your login | Request a token with client credentials and selected scopes. | The existing workspace service account. |

### Use your identity

Authenticate the workspace client and POST these form fields to Keycloak's
`token_endpoint`:

```text
grant_type=urn:ietf:params:oauth:grant-type:token-exchange
subject_token=<your-human-access-token>
subject_token_type=urn:ietf:params:oauth:token-type:access_token
requested_token_type=urn:ietf:params:oauth:token-type:access_token
scope=ws-alice:vclusters_vc0_demo
audience=ws-alice
audience=workspace-api
```

Select only the scopes needed for the task. The token uses your identity.

### Use the workspace service account

Authenticate the same client and select the task scopes. Curl prompts for
the client secret:

```bash
curl --fail-with-body --user 'ws-alice' \
  --data-urlencode 'grant_type=client_credentials' \
  --data-urlencode 'scope=ws-alice:vclusters_vc0_demo' \
  https://iam.example.org/realms/workspaces/protocol/openid-connect/token
```

Use the endpoint from issuer discovery. No human login is needed.

Give the agent the `access_token` value in a private file. Keep the client
secret, login and refresh credentials, and broader tokens outside its access.

## Select scopes

Separate scopes with spaces. Available scopes depend on account grants and
Keycloak policy; selecting scopes does not change account permissions.

| Task | Scope for workspace `ws-alice` |
| --- | --- |
| Namespace profile `demo` in `vc0` | `ws-alice:vclusters_vc0_demo` |
| Cluster-admin in `vc0` | `ws-alice:vclusters_vc0_cluster-admin` |
| S3 export `project-a` | `ws-alice:s3_project-a` |
| PostgreSQL, Valkey, registry, or custom credentials | `ws-alice:ws_api` |

A profile-only token must omit `ws_api`, human workspace roles, and unselected
profiles. Add `ws_api` only when the task needs general service credentials.
The trusted issuer must check the returned token's roles, audiences, and expiry
before it passes the token to an agent. If the claims are broader than requested,
stop and ask the platform operator to check Keycloak scope mappings.

## Use the agent token

For service credentials, send it as a Bearer token to
`GET /workspaces/<workspace>?resolve_connections=<type>:<name>`.
Use the connection's published `type` and `name`, for example
`vcluster:vclusters.vc0.demo`, `s3-export:project-a`, or `postgres:pg0`.
See [connection selectors](permissions.md#select-connections).

### Headless kubectl

Run the provider helper with the token file and downloaded namespace profile:

```bash
DATALAB_ACCESS_TOKEN_FILE=/private/task-access-token \
  kubectl --kubeconfig ./workspace.kubeconfig -n demo get pods
```

Alternatively, in a private copy of the kubeconfig, replace the selected user's
`exec` entry with:

```yaml
user:
  tokenFile: /private/task-access-token
```

Keep the server, CA, context, and namespace. Restrict access to both files and run
`kubectl --kubeconfig /private/task.kubeconfig get pods`. A namespace setting
does not limit a cluster-admin token.

A successful read confirms access to that namespace. If login fails or kubectl
returns `Forbidden`, use the [failure checks](operations.md#diagnose-failures).
Keep the profile name and error message; do not include the token or kubeconfig.

## Expiry, logout, and revocation

Keycloak sets the expiry for both token types. There is no standard per-request
expiry parameter.

- **Your identity:** an exchanged token normally expires no later than its source
  access token. Logout can end renewal, but offline grants can allow renewal
  after logout. Keycloak does not chain access-token revocation.
  See [token exchange](https://www.keycloak.org/securing-apps/token-exchange#_revocation).
- **Service account:** the configured realm/client lifespan applies, independently
  of your login or logout.
  See [service accounts](https://www.keycloak.org/docs/latest/server_admin/index.html#_service_accounts).

For longer tasks, the human or trusted issuer supplies replacement access
tokens. Keep renewal credentials outside the agent's access. Services that
validate JWTs locally can accept issued tokens until expiry, even after logout
or revocation. Immediate rejection needs checks on every access path; see
[operator requirements](https://github.com/versioneer-tech/workspace-r/blob/main/SECURITY.md#identity-provider-and-proxy-dependencies).

Token expiry does not invalidate static service credentials already retrieved
with `ws_api`. Those credentials need separate revocation or rotation.
