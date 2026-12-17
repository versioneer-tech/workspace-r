# Manage a workspace

Open `/workspaces` on your platform, sign in, and select your workspace. If it
is missing, ask its admin to check your membership. The dashboard shows services
and connections. Use **Management** to request changes. Available actions depend
on your [permissions](permissions.md) and the installed providers.

## Get connection details

Expand a dashboard service, wait for **Ready**, then copy or download its
connection details. Workspace members can copy the client secret under
**OAuth2**, by expanding the row with the client name and issuer.

For your own Kubernetes access, use [human login](workspace-tokens.md#human-login).
To give an agent selected access, use [agent access](workspace-tokens.md#agent-access).
**Data Browsing** appears below **Management** when the provider enables it.
Its status badge shows availability; open it when ready. Other ready browser
services appear under **Links**.

### Connect a client

Use the endpoint and credentials from the selected ready connection:

| Service | Client setup |
| --- | --- |
| Virtual Kubernetes | Download the kubeconfig, then follow [human login](workspace-tokens.md#human-login) or [headless kubectl](workspace-tokens.md#headless-kubectl). |
| PostgreSQL | Set the host, port, user, password, and database in a PostgreSQL client. Use `host_external` when supplied for access outside the cluster. |
| Valkey | Use a Redis-compatible client with the supplied host, port, user, password, and database. Add the configured prefix to keys. |
| S3 bucket | Set the endpoint, region, access key, and secret key in your client. |
| S3 export | Use the published endpoint and virtual bucket. For a private export, use the keys and session token. For a public export, use unsigned requests. See [S3 exports](permissions.md#s3-exports). |

See [AWS CLI access](#aws-cli-access) for S3 commands and downloads.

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

For a public export or a bucket with AWS keys, select **Copy AWS CLI command**
or **Download AWS config**. To use the config on Linux or macOS, point the AWS
CLI at the downloaded file. Replace the filename and bucket with yours:

```bash
AWS_CONFIG_FILE=./imagery-aws.config AWS_SHARED_CREDENTIALS_FILE=/dev/null \
  aws --profile default --no-sign-request s3 ls s3://imagery/
```

Use `--no-sign-request` for public exports. Omit it for a bucket with AWS keys.
The bucket config contains credentials. Set its permissions to `0600` and
keep copied credentials out of shared clipboards, shell history, and logs.

For a private export, install the AWS CLI and Python 3.10 or later on Linux or
macOS. Select **Download AWS config** and run the AWS CLI with that file:

```bash
AWS_CONFIG_FILE=./imagery-aws.config AWS_SHARED_CREDENTIALS_FILE=/dev/null \
  aws --profile default s3 ls s3://imagery/
```

The config contains the Python `credential_process` helper. For device login,
run the AWS command in a terminal to enter the workspace client secret and
get a browser approval code. You can set `DATALAB_CLIENT_SECRET_FILE` to a
private file containing only the client secret. To save a prompted secret, set
`DATALAB_S3_STORE_CLIENT_SECRET=1` when you sign in.

Select another login mode by setting `DATALAB_S3_AUTH_MODE` before running
the same AWS command:

| Mode | Credential source |
| --- | --- |
| `device` (default) | Approve the login in your browser. |
| `client-credentials` | Set `DATALAB_CLIENT_SECRET_FILE` for the workspace service account. |
| `token` | Set `DATALAB_ACCESS_TOKEN_FILE` to a file containing only the [selected token](workspace-tokens.md#agent-access). Replace the token when it expires. |

Use the profile for `s3` and `s3api` requests to the export endpoint. AWS CLI
endpoint flags and environment variables can override the address in the
config. Supply `--region <region>` if the export needs a region and does not
publish one.

The helper caches device and service-account tokens under `~/.cache/datalab/s3/`
or `$XDG_CACHE_HOME/datalab/s3/`. Each entry is keyed by issuer, workspace client,
export scope, and login mode. Set `DATALAB_S3_CACHE_DIR` to use another directory.
If only `DATALAB_TOKEN_CACHE_DIR` is set, the helper uses its `s3/` subdirectory.
Cache directories use mode `0700` and files use `0600`. Device renewal uses a
refresh token if Keycloak issued one, and needs the client secret. When the
session expires, run the AWS command in a terminal to sign in again. Supplied
access tokens stay in the file you manage.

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
