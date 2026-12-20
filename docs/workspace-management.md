# Manage a workspace

Select **Continue** on the landing page or open `/workspaces` directly.
Sign in if prompted and select your workspace. If it's missing, ask the
workspace admin to check your access.

Admins can add members and resources under **Management**. Your
[permissions](permissions.md) and the installed providers determine which
options you see.

## Get connection details

On the dashboard, expand a service marked **Ready** to copy or download
its connection details. Look under **Links** for web interfaces. You can
open **Data Browsing** when it shows **Ready** or **Read-only**.

### Connect a client

| Service | What to use |
| --- | --- |
| Virtual cluster | Choose the kubeconfig for [browser login](workspace-tokens.md#human-login) or [a token file](workspace-tokens.md#headless-kubectl). |
| PostgreSQL | Enter the host, port, user, and password. Choose a database from `names`. Outside the cluster, use `host_external` if available. |
| Valkey | Enter the user and password in a Redis-compatible client. If the host and port are missing, ask the operator for the [Valkey endpoint](https://provider-datalab.versioneer.at/latest/how-to-guides/usage_concepts/#valkey). Add the configured prefix to each key. |
| S3 bucket | Use the [AWS CLI](#buckets-with-access-keys) or enter the endpoint, region, access keys, and any session token in your client. |
| S3 export | Select **Browse files** or **STAC catalog** if available. For S3 clients, use the [AWS CLI](#aws-cli-access) or the [export connection fields](permissions.md#s3-exports). |

In this example, expand **pg0** under **Stores** and select `analytics`
in your client. The [PostgreSQL connection](https://provider-datalab.versioneer.at/latest/how-to-guides/usage_concepts/#postgresql)
defaults to the administrative database `postgres`.

![Sample PostgreSQL connection with dbname set to postgres and analytics listed under names](imgs/postgres.png)

Test the connection by reading a file, querying the database, or listing
Pods. Addresses ending in `.svc` require access to the cluster network.
If you can't connect, keep TLS checks enabled and tell the
[platform operator](operations.md#diagnose-failures) which service and error you saw.

## AWS CLI access

An export gives read-only access to a bucket or part of it. You can use a
[shared export](permissions.md#s3-exports) without joining the workspace.

For a **public export**, select the copy icon next to the S3 address on the
dashboard and run the command in a terminal. The command lists files without
signing in.

### Private export login

On Linux or macOS, install the AWS CLI and Python 3.10 or later as `python3`.

1. In the profile menu, select **Download AWS config for exports**.
   Keep `<username>.exports.awsconfig` for all exports in the same Keycloak realm.
2. Select the copy icon next to the S3 address. Run the command from the
   download directory. If you moved the file, adjust `AWS_CONFIG_FILE`.
3. When prompted, open the URL, enter the code, and sign in with the account
   that has access. The command lists the files in the export.

The command supplies the export's endpoint, signing region, and signing ID. The config runs
a Python helper through [`credential_process`](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sourcing-external.html)
and contains no token or client secret. [Scripts and agents](workspace-tokens.md#private-s3-exports)
can use the same config with a token file.

#### Login cache

The helper reuses your login across exports and prints the cache path when
it saves or refreshes a token. If renewal fails, sign in again from a terminal.

The default is `~/.cache/datalab/s3/` or `$XDG_CACHE_HOME/datalab/s3/`.
Set `DATALAB_S3_CACHE_DIR` to change it. If you set only `DATALAB_TOKEN_CACHE_DIR`,
the helper uses its `s3/` subdirectory. You must own the directory (mode
`0700`) and files (`0600`).

### Buckets with access keys

Expand **primary** under **Buckets** and select **Download AWS config**.
The file is named `<workspace-name>.awsconfig`. The file and the copied
AWS CLI command both contain your keys. Keep them out of shared clipboards,
shell history, and logs.

Run these commands from the download directory. Replace `ws-alice` and `imagery`
with your workspace and bucket names.

```bash
chmod 600 ws-alice.awsconfig
AWS_CONFIG_FILE=./ws-alice.awsconfig AWS_SHARED_CREDENTIALS_FILE=/dev/null \
  aws --profile default s3 ls s3://imagery/
```

This lists the bucket without using your usual AWS credentials file.
Use the profile only for `s3` and `s3api`. Both `--endpoint-url` and
[AWS environment variables](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-endpoints.html)
can change the destination. Add `--region <region>` if needed.

## Create a workspace

Only global API admins can create or delete workspaces.

1. Select **Create workspace** on the workspace list.
2. Fill in the [workspace name](#api-data-and-names) after any fixed prefix
   and the owner's username.
3. Choose a **Composition** (resource template) for each provider.
   Keep the default **Configuration** unless you need a platform override.
4. Select **Create** and open the new workspace.

To delete a workspace, select **Delete workspace** on the list and confirm.
This requests deletion of its Storage and Datalab resources.

## Choose how to share data

| Who needs access? | What to use |
| --- | --- |
| A colleague who works on the whole project | [Workspace membership](#members) |
| Another workspace that needs read and write access to a bucket | [Linked bucket](#request-access-to-another-workspaces-bucket) |
| A partner who only needs to read selected files | [Private export](#share-a-private-export) |
| Anyone, without signing in | [Public export](#exports) |
| An agent that needs temporary read access to one private export | [Scoped token](workspace-tokens.md#private-s3-exports) |

## Members

Both `user` and `admin` members can read service credentials and the
workspace client secret. Datalab members also receive the `cluster-admin`
profile for each virtual cluster. Use an [export](#exports) if someone
only needs to read files.

Under **Management → Members**, select **Add Member**. Enter the username,
choose `user` or `admin`, and confirm with **Add Member**.

To change a role, edit the table and select **Save**. The owner's role is fixed.

![Management shows the owner, a member with the user role, and the Add Member button](imgs/members.png)

## Buckets

### Create a bucket

Under **Management → Buckets**, select **Add Bucket** and enter a name.
Enable **Discoverable** if other workspaces should be able to find the
bucket and request access. Confirm with **Add Bucket**.

### Request access to another workspace's bucket

The web interface requests `ReadWrite` access for your workspace. If you
only need to read selected files, ask the owner for a [private export](#share-a-private-export).

1. Open **Management → Buckets → Linked Buckets**.
2. Enable **Show all available buckets** and select **Request bucket access**
   next to the bucket.
3. Check **Linked Buckets** for the owner's decision.

Admins of the owning workspace can review the **Workspace** and **Permission**
columns under **Management → Requested Buckets**, then grant, deny, or revoke access.

### Set lifecycle rules

Open **Lifecycle rules** for the bucket and select **Add rule**. Choose the
target, **Notify** or **Delete**, and a minimum age or a fixed time.
Select **Apply**, then **Save**.

## Exports

A workspace admin can create up to 20 read-only exports. For example,
in `ws-alice`, share the `2026/` prefix of the `imagery` bucket as `project-a`.

| Who reads the file | S3 address |
| --- | --- |
| Your team | `s3://imagery/2026/map.tif` |
| Export recipient | `s3://project-a/map.tif` |

Check that the workspace can read the source. The export includes every
file under the prefix, even if the STAC catalog lists only some of them.

1. Open **Management → Exports** and select **Add export**.
2. Enter the [export name](#api-data-and-names) and source bucket. Leave **Source prefix** empty
   for the whole bucket or enter a relative path ending in `/`, such as `2026/`.
3. For a STAC catalog, enter the GeoParquet file's path relative to the
   export, such as `catalog.parquet`, in **Catalog name**. Otherwise leave it empty.
4. Exports are private by default. Enable **Public** only if anyone should
   be able to read the files without signing in.
5. Select **Add export** and check the dashboard for the available links
   and [AWS CLI command](#aws-cli-access).

For a public export, test the **Browse files** link in a browser where
you are signed out. For a [private export](#share-a-private-export),
grant access to each external recipient.

![Add export form for project-a with source imagery/2026/, catalog.parquet, and Public off](imgs/export.png)

### Share a private export

People outside the workspace need the `s3_<export>` role on the workspace
client in Keycloak. They can read the export without becoming members.

1. For `project-a`, assign the recipient the `s3_project-a` role on the
   `ws-alice` client. If you lack [role-mapping permission](https://provider-datalab.versioneer.at/latest/how-to-guides/s3-exports/#grant-john-access),
   ask the platform operator to assign it.
2. When **Browse files** is available on the dashboard, send the recipient
   its link. Ask them to sign in with their own account and open `map.tif`.
3. For S3 access, the recipient can use the [AWS CLI](#private-export-login).
   If the export is missing from their dashboard, check the
   [token roles and audiences](permissions.md#s3-exports).

To end one recipient's access, remove their role mapping in Keycloak.
[Issued tokens](workspace-tokens.md#expiry-logout-and-revocation) can
still work until they expire.

### Remove an export

To change the source, create an export with a new name. To remove an export,
select **Remove**, type its name, and confirm with **Remove export**.
The source objects stay in the bucket. Wait for removal to finish and avoid
reusing the name while old links, tokens, or cached views may still work.

## Stores

1. Open **Management → Stores** and select **Add Store**.
2. Choose **Database (Postgres)** or **Cache (Valkey)**. Enter a name, size,
   and a comma-separated list of database names or key prefixes.
3. Select **Add Store**. When the store is ready, copy its connection details
   from the dashboard.

All databases or key prefixes in a store share credentials. Valkey prefixes
do not isolate users. Scheduled backups require CSI snapshot support.

## Virtual clusters

Access profiles apply to an existing virtual cluster. New workspaces
start without one unless the platform operator sets [`USE_VCLUSTER=true`](operations.md#configuration)
to create `vc0`. If your workspace has no cluster, ask the operator to
[add one to the Datalab](https://provider-datalab.versioneer.at/latest/how-to-guides/vcluster/).
Workspace owners with permission to update the Datalab through the host
API can also do this.

1. Under **Management → Vclusters**, select **Add access profile** for the cluster.
2. Enter a profile name and namespace. Choose `view`, `edit`, or `admin`
   and confirm with **Add access profile**.
3. When the profile is ready, select its scope for [browser login](workspace-tokens.md#human-login)
   or download its kubeconfig for [headless kubectl](workspace-tokens.md#headless-kubectl).

The [profile role](permissions.md#credentials) and Kubernetes bindings
limit what a token can do. Adding a namespace profile leaves members'
existing cluster administrator access in place.

To remove an additional profile, select **Remove** and confirm with
**Remove access profile**. This blocks new downloads. Issued tokens can
still work until they expire.

## Volumes

Under **Management → Volumes**, select **Add volume**. Enter a name and a
positive whole number with `Mi`, `Gi`, or `Ti`, such as `500Mi` or `2Gi`.
Confirm and check the persistent volume claim (PVC) and backup status in the table.

To use the volume in a virtual cluster, bind it to a PVC there.

1. Open **Management → Vclusters** and find **Volume bindings** for the cluster.
2. Select **Add volume binding**, choose an available volume, and enter the
   target namespace and PVC name.
3. Confirm with **Add volume binding** and configure your workload to mount
   the PVC. It can stay `Pending` until the workload starts.

Each volume can have one binding across all clusters. With `ReadWriteOnce`,
several Pods on the same node can still mount it.

Stop and remove the Pods that use the volume before you select **Remove binding**.
The host volume stays intact. The volume and old PVC name remain reserved
until [cleanup](operations.md#volume-binding-cleanup) finishes.

## API data and names

In the UI, use lowercase letters, digits, and hyphens. End with a letter
or digit.

| Name | Length | First character |
| --- | --- | --- |
| Workspace (including prefix), store, access profile | 1–30 | Letter or digit |
| Bucket | 3–30 | Letter or digit |
| Volume | 1–30 | Letter |
| Binding target namespace and PVC | 1–63 | Letter |
| [Export](https://provider-datalab.versioneer.at/latest/how-to-guides/s3-exports/#virtual-exports) | 3–40 | Letter |

For API requests, see the [installed schema](api.md) and
[connection selectors](permissions.md#select-connections).
