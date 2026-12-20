# Human and agent access

For kubectl, download a kubeconfig from **Virtual clusters** on the dashboard.

| Sign-in method | Kubeconfig |
| --- | --- |
| [Browser login](#human-login) | Built-in `cluster-admin` profile. You need its role to download it. |
| [Token file](#headless-kubectl) | Namespace profile for the task |

For private S3 exports, see [AWS CLI login](workspace-management.md#private-export-login).
To delegate a task, [issue an agent token](#agent-access).

## Human login

You need kubectl, Python 3, and [access to the workspace client secret](permissions.md#credentials).
Your Keycloak account needs the `offline_access` role, and the realm must
allow offline sessions. If you only have a namespace profile, use a
[token file](#headless-kubectl).

1. Expand the cluster's `cluster-admin` row and select **Download kubeconfig**.
   Save it as `workspace.kubeconfig`.
2. Under **OAuth2**, expand the row with your workspace's client name and
   issuer. Save only the client secret in a private file.
3. For **namespace access only**, replace the permission after `--scope` in
   a private copy of the kubeconfig with your [assigned scope](#select-scopes).
   For `ws-alice:vclusters_vc0_demo`, use `-n demo get pods` in place of
   `get namespaces` below.
4. Run kubectl with your file paths. When prompted, open the URL, enter the
   code, and sign in with your Keycloak account.

```bash
chmod 600 /private/workspace-client-secret
DATALAB_CLIENT_SECRET_FILE=/private/workspace-client-secret \
  kubectl --kubeconfig ./workspace.kubeconfig get namespaces
```

The client secret identifies the application. Your browser login determines
which user kubectl acts as. The helper reuses and renews that login for the
same issuer, client, and scopes. See [how to switch accounts](#refresh-the-browser-login-once)
or the [provider guide to scopes and caching](https://provider-datalab.versioneer.at/latest/how-to-guides/vcluster-access/#human-access).

## Agent access

A person or trusted service issues the token. Use [your identity](#use-your-identity)
if the agent acts on your behalf. Use the [workspace service account](#use-the-workspace-service-account)
for jobs that run independently of your login.

### Select scopes

A scope selects a permission the account already has. Separate multiple
scopes with spaces.

| Task | Scope for `ws-alice` |
| --- | --- |
| Use namespace profile `demo` in `vc0` | `ws-alice:vclusters_vc0_demo` |
| Administer `vc0` | `ws-alice:vclusters_vc0_cluster-admin` |
| Read private S3 export `project-a` | `ws-alice:s3_project-a` |
| Read PostgreSQL, Valkey, registry, or custom credentials | `ws-alice:ws_api` |

Both examples request access to `demo` in `vc0`. Find `token_endpoint` at
`<issuer>/.well-known/openid-configuration`.

### Use your identity

Use a source token issued to `ws-alice` or with `ws-alice` in `aud`. If your
platform restricts exchange to the source token's scopes, the source token
must already include the requested scope.

Authenticate as the workspace client and POST these form fields to
`token_endpoint`. Replace `workspace-api` with your configured API audience.

```text
grant_type=urn:ietf:params:oauth:grant-type:token-exchange
subject_token=<your-human-access-token>
subject_token_type=urn:ietf:params:oauth:token-type:access_token
requested_token_type=urn:ietf:params:oauth:token-type:access_token
scope=ws-alice:vclusters_vc0_demo
audience=ws-alice
audience=workspace-api
```

Check that the result has both audiences and only `vclusters_vc0_demo` in
`resource_access.ws-alice.roles`.

### Use the workspace service account

Replace the URL with your token endpoint. Curl prompts for the client secret.

```bash
curl --fail-with-body --user 'ws-alice' \
  --data-urlencode 'grant_type=client_credentials' \
  --data-urlencode 'scope=ws-alice:vclusters_vc0_demo' \
  https://iam.example.org/realms/workspaces/protocol/openid-connect/token
```

## Use the agent token

Before handing over the token, check its roles, audiences, and expiry.
For a single profile, reject tokens that include other profiles, `ws_api`,
`ws_access`, or `ws_admin`. If permissions differ from your request, ask
the platform operator to check the Keycloak scope mappings.

Give the agent only the `access_token` value in a private file. Keep the
client secret, original login, and refresh token private. For service
credentials such as a database password, [request the connection through the API](api.md#get-a-connection).

### Headless kubectl

Save the `demo` namespace profile as `demo.kubeconfig` and supply its token.

```bash
DATALAB_ACCESS_TOKEN_FILE=/private/task-access-token \
  kubectl --kubeconfig ./demo.kubeconfig -n demo get pods
```

To use kubectl without the Python helper, replace the user's `exec` entry
in a private copy of the kubeconfig. Keep the server, CA, context, and namespace.

```yaml
user:
  tokenFile: /private/task-access-token
```

Run `kubectl --kubeconfig /private/task.kubeconfig -n demo get pods`.
Selecting a namespace does not restrict a cluster-admin token.
If login fails or kubectl returns `Forbidden`, see [troubleshooting](operations.md#diagnose-failures).

### Private S3 exports

For an agent that only reads `project-a`, [issue a token](#agent-access)
with the scope `ws-alice:s3_project-a` in place of the virtual cluster scope.
Download the [shared AWS config](workspace-management.md#private-export-login).
In the agent's shell, switch to the download directory, set these variables,
and run the command from the export row.

```bash
export DATALAB_S3_AUTH_MODE=token
export DATALAB_ACCESS_TOKEN_FILE=/private/task-access-token
```

The helper skips login and caching. For `project-a`, the token needs audience
`ws-alice` and exactly one role in that workspace, `s3_project-a`.

A trusted service can instead set `DATALAB_S3_AUTH_MODE=client-credentials`
and point `DATALAB_CLIENT_SECRET_FILE` at its private workspace secret file.
The helper caches service account tokens separately for each workspace and export.

## Expiry, logout, and revocation

Keycloak sets the token lifetime. For longer tasks, issue a replacement
access token when needed. Keep renewal credentials with the issuer.

- An [exchanged token](https://www.keycloak.org/securing-apps/token-exchange#_revocation)
  normally expires no later than the original. Revoking the original access
  token does not revoke the exchanged one.
- A [service account token](https://www.keycloak.org/docs/latest/server_admin/index.html#_service_accounts)
  follows the realm or client lifetime, independently of your login.

Services that validate tokens locally can accept them until expiry, even
after logout or revocation. Offline sessions can survive logout.
[Operators](operations.md#identity-provider-and-proxy-dependencies) must
revoke or rotate static credentials retrieved with `ws_api` separately.

## Refresh the browser login once

1. Save a private copy of the browser login kubeconfig as
   `workspace-force-login.kubeconfig`. Append `- --force-login` to the
   user's `exec.args` list.
2. Run the command below once. To switch accounts, open the login link
   in a private browser window.

```bash
DATALAB_CLIENT_SECRET_FILE=/private/workspace-client-secret \
  kubectl --kubeconfig ./workspace-force-login.kubeconfig get --raw=/version
```

Return to the original kubeconfig to reuse the new login. For a profile that
uses a token file, replace the token in the file.

## Device login from another client

Look up both endpoints at `<issuer>/.well-known/openid-configuration`.
Authenticate the workspace client on both requests.

1. Request a code at `device_authorization_endpoint` with
   `scope=openid <selected-scopes>`.
2. Poll `token_endpoint` with the device code and
   `grant_type=urn:ietf:params:oauth:grant-type:device_code`.
   Follow the polling interval and any `slow_down` response.
