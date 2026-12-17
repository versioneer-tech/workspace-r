# Manage a workspace

Open `/workspaces` on your platform, sign in, and select your workspace. If it
is missing, ask its admin to check your membership. The dashboard shows services
and connections. Use **Management** to request changes. Available actions depend
on your [permissions](permissions.md) and the installed providers.

## Get connection details

Expand a dashboard service, wait for **Ready**, then copy or download its
connection details. To copy the workspace client secret, expand the row with
the client name and issuer under **OAuth2**. For an agent,
[issue a token for its task](workspace-tokens.md#agent-access).

If the provider enables **Data Browsing**, open it below **Management** when
its badge shows **Ready** or **Read-only**. Other browser services appear
under **Links**.

### Connect a client

| Service | Client setup |
| --- | --- |
| Virtual Kubernetes | Download the kubeconfig, then follow [human login](workspace-tokens.md#human-login) or [headless kubectl](workspace-tokens.md#headless-kubectl). |
| PostgreSQL | Set the host, port, user, password, and database in a PostgreSQL client. Use `host_external` when supplied for access outside the cluster. |
| Valkey | Use a Redis-compatible client with the supplied host, port, user, password, and database. Add the configured prefix to keys. |
| S3 bucket | Use the [AWS CLI](#aws-cli-access) or set the endpoint, region, keys, and any session token in your client. |
| S3 export | Use the [AWS CLI](#aws-cli-access) with the virtual bucket. For other clients, see [S3 export fields](permissions.md#s3-exports). |

Cluster-local `.svc` hosts need access from the service network. If no external
endpoint is published, ask the platform operator for the supported network
path. Keep the platform's TLS settings; do not disable certificate checks.

Confirm access with a read in the selected database, bucket, or Kubernetes
namespace. **Ready** confirms provider state; it does not test your network or
client login. If access fails, keep the service name and error message and use
[failure checks](operations.md#diagnose-failures) with your platform operator.

## Create a workspace

Global API administrators can create workspaces:

1. On the workspace list, select **Create workspace**.
2. Enter a name after any fixed prefix, then enter the owner's username.
3. For each provider, choose a **Composition**. This selects the resource template.
   Keep its default **Configuration**, or choose an override supplied by your platform.
   Storage and Datalab can use different choices.
4. Select **Create**, open the workspace, and wait for its services to become ready.

To delete a workspace, use its delete button on the workspace list and confirm.
This also requests deletion of its Storage and Datalab resources.

## Members

1. Open **Management → Members** and select **Add Member**.
2. Enter the username, choose a role, and confirm with **Add Member**.

To change an existing member's role, edit the table and select **Save**.
The owner's role cannot be changed here.

## Buckets

### Create a bucket

1. Open **Management → Buckets** and select **Add Bucket**.
2. Enter a name. Enable **Discoverable** to let other workspaces find the bucket.
   Confirm with **Add Bucket**.
3. Use the dashboard connection when the bucket is ready.

### Request access to another workspace's bucket

1. Under **Management → Buckets → Linked Buckets**, enable **Show all available buckets**.
2. Find the bucket and select **Request bucket access**.
3. Check **Linked Buckets** for approval by the owning workspace's admin.

To grant, deny, or revoke a request for a bucket you own, open
**Management → Requested Buckets** in the owning workspace.

### Set lifecycle rules

Open **Lifecycle rules** for the bucket. Choose a target, a `Notify` or
`Delete` action, and a minimum age or fixed time. Select **Apply**, then
**Save** to submit the bucket changes.

## Exports

Workspace administrators with `ws_admin` can create and remove public and
private exports. Members with `ws_access` can view exports.

1. Open **Management → Exports** and select **Add export**.
2. Enter an export name, source bucket, and optional source prefix. Use
   3–40 lowercase letters, digits, or hyphens for the name. Start with a
   letter and end with a letter or digit. The empty prefix selects the
   whole bucket. Other prefixes must end with `/`.
3. Optionally enter a **Catalog name**: the name or relative path of the STAC
   GeoParquet file inside the export source, such as `catalog.parquet` or
   `catalogs/imagery.parquet`. The default is empty, which disables the STAC
   catalog endpoint.
4. Keep the export private, or enable **Public** to permit anonymous reads.
   Select **Add export** and wait for provider readiness.

Each export is read-only and has a fixed source. The dashboard shows its
visibility, readiness, browser and STAC links, and available S3 access.
The provider permits up to 20 exports; see its
[source and name rules](https://provider-datalab.versioneer.at/1.0.0-rc.6/how-to-guides/s3-exports/#virtual-exports).

To remove an export, select **Remove**, type its name, and confirm with
**Remove export**. Wait for the provider to remove access. The source
objects remain. Previously issued download links can still work. Avoid
reusing the name while old tokens or cached views can remain valid.

### AWS CLI access

Select **Download AWS config** on the dashboard. For a public export or a
bucket with AWS keys, you can also select **Copy AWS CLI command**. The bucket
command and config both contain the keys. Keep them out of shared clipboards,
shell history, and logs.

On Linux or macOS, run the AWS CLI from the download directory. Private
exports also need Python 3.10 or later as `python3`. Replace `imagery` with
the bucket or export name. For a **public export**, add `--no-sign-request`
before `s3`.

```bash
chmod 600 imagery-aws.config
AWS_CONFIG_FILE=./imagery-aws.config AWS_SHARED_CREDENTIALS_FILE=/dev/null \
  aws --profile default s3 ls s3://imagery/
```

This lists objects without reading your usual AWS credentials file. Use this
profile only for `s3` and `s3api`. The `--endpoint-url` option and
[AWS environment variables](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-endpoints.html)
can override the destination. If the service requires a region and the
config omits it, add `--region <region>`.

#### Private export login

The AWS CLI runs the embedded Python helper through
[`credential_process`](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sourcing-external.html).
The download contains no client secret or token. Use the same config for
all three modes. If you supply a file, keep it private and put only the
secret or token in it.

| `DATALAB_S3_AUTH_MODE` | What to supply |
| --- | --- |
| `device` (default) | Enter the client secret from **OAuth2** in the terminal or set `DATALAB_CLIENT_SECRET_FILE`. Open the displayed URL and enter the code. |
| `client-credentials` | For the workspace service account, set `DATALAB_CLIENT_SECRET_FILE` to the secret file's path. |
| `token` | Set `DATALAB_ACCESS_TOKEN_FILE` to a [token file for this export](workspace-tokens.md#agent-access). Replace it at expiry. The helper skips login and caching. |

For example, request scope `ws-alice:s3_imagery` for the `imagery` export.
The token must include audience `ws-alice` and only the `s3_imagery` role
for that workspace.

#### Login cache

The default is `~/.cache/datalab/s3/` or `$XDG_CACHE_HOME/datalab/s3/`.
Set `DATALAB_S3_CACHE_DIR` to choose another directory. If you set only
`DATALAB_TOKEN_CACHE_DIR`, the helper uses its `s3/` subdirectory.
You must own the cache directory (mode `0700`) and its files (`0600`).

- `<hash>.json` holds tokens for one issuer, workspace client, export scope,
  and login mode. The device code stays in memory.
- `client-<hash>.json` holds a prompted secret only if you set
  `DATALAB_S3_STORE_CLIENT_SECRET=1` at login. All exports for the same issuer
  and workspace client share it. The helper never copies a secret from a file.

Device login uses the client secret and a refresh token to renew access.
If Keycloak omits the refresh token or the session expires, sign in again
from a terminal. The service account uses its secret file to get a new token.

## Stores

1. Open **Management → Stores** and select **Add Store**.
2. Choose PostgreSQL or Valkey. Enter a name, storage size, and comma-separated
   database names or key prefixes. Confirm with **Add Store**.
3. When the instance is ready, copy its connection details from the dashboard.

Each instance has its own credentials. Databases or prefixes in that instance
share those credentials; Valkey prefixes do not isolate users. Scheduled
backups need platform support for CSI snapshots.

## Virtual clusters

To add namespace access to an existing virtual cluster:

1. Open **Management → Vclusters** and select **Add access profile** for the cluster.
2. Enter the profile name and namespace. Choose `view`, `edit`, or `admin`,
   then confirm with **Add access profile**.
3. When the profile is ready, download its kubeconfig from the dashboard.
   Follow [the token guide](workspace-tokens.md#headless-kubectl) for headless access.

Token roles and Kubernetes bindings determine access. The token needs the
[matching profile role](permissions.md#credentials); the kubeconfig selects the
server and default namespace. Removing a profile blocks new credential reads;
issued tokens can remain valid until expiry.

## Volumes

Open **Management → Volumes**, select **Add volume**, enter its name and size,
and confirm in the dialog. Names start with a letter. Sizes use positive
integers in Mi, Gi, or Ti, such as `500Mi` or `2Gi`. Check the PVC and backup
status in the table.

To use a volume inside a virtual cluster:

1. Open **Management → Vclusters** and find **Volume bindings** for the cluster.
2. Select **Add volume binding**, choose the volume, and enter the target namespace and PVC name.
3. Confirm with **Add volume binding**, then configure your workload to use that PVC.

Each volume can have one binding across all virtual clusters. Unavailable volumes
are disabled in the selector; reload to check again. A PVC can stay `Pending`
until a workload starts; a binding alone does not confirm that a Pod has mounted it.

Before selecting **Remove binding**, stop and remove the Pods that use the
volume. Removal keeps the host volume. The volume and its old target PVC name
stay reserved until cleanup finishes. If they remain unavailable, ask your
platform admin to check [binding cleanup](operations.md#volume-binding-cleanup).

Volumes use `ReadWriteOnce`, which permits multiple Pods on the same node.
One binding does not enforce a single consuming Pod.

## API data and names

Use the running API's `/docs` page for request fields and response schemas.
[Connection selectors](permissions.md#select-connections) let API clients
request individual service credentials.

Workspace, store, bucket, and profile names use 1–30 lowercase letters,
digits, or hyphens, and start
and end with a letter or digit. Bucket names need at least three characters.
Binding target names start with a letter and have at most 63 characters.

Management shows your requested configuration. The dashboard shows the provider's
reported state, so changes can take time to appear there.
