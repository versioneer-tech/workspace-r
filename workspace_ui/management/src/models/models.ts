import type {WorkspaceStatus} from '@/types/workspace'

export type UserPermission =
  | 'VIEW_BUCKETS'
  | 'VIEW_CONNECTION_CREDENTIALS'
  | 'VIEW_OAUTH2_CREDENTIALS'
  | 'VIEW_MEMBERS'
  | 'VIEW_STORES'
  | 'VIEW_VCLUSTERS'
  | 'VIEW_VOLUMES'
  | 'VIEW_EXPORTS'
  | 'MANAGE_BUCKETS'
  | 'MANAGE_MEMBERS'
  | 'MANAGE_STORES'
  | 'MANAGE_VCLUSTERS'
  | 'MANAGE_VOLUMES'
  | 'MANAGE_EXPORTS'

export type StoreType = 'database' | 'cache'

export type BucketLifecycleRuleMode = 'Notify' | 'Delete'

export interface WorkspaceUser {
  name: string
  permissions: UserPermission[]
}

export interface Membership {
  id?: string  // client-side Id
  member: string
  role: string
  creation_timestamp?: string | undefined
  isNew?: boolean
  isPending?: boolean
}

export interface Connection {
  name: string
  type: string
  ready: boolean
  secret_ref?: { name: string; namespace: string }
  scope?: string
  bucket?: string
  endpoint?: string
  region?: string
  expiration?: string
  public?: boolean
  signing_id?: string
  names?: string[]
  instance?: string
  group?: string
  target_namespace?: string
  role?: string
  credentials?: Record<string, string>
  resolution_error?: string
}

export interface OAuth2Connection {
  name: string
  type: string
  ready: boolean
  issuer_url: string
  credentials?: Record<string, string>
  resolution_error?: string
}

export interface Store {
  id: string  // client-side Id
  name: string
  type: StoreType
  instance?: string
  storage?: string | undefined
  names?: string[]
  backups?: boolean
  creation_timestamp?: string | undefined
  isNew?: boolean
  isPending?: boolean
}

export interface VClusterGroup {
  name: string
  namespace: string
  role: string
  ready?: boolean
}

export interface VCluster {
  name: string
  groups: VClusterGroup[]
  volume_bindings?: VolumeBinding[]
}

export interface VolumeTarget {
  namespace: string
  name: string
}

export interface VolumeBinding {
  name: string
  target: VolumeTarget
}

export interface Volume {
  name: string
  storage?: string
  backups?: boolean
  phase?: 'Pending' | 'Bound' | 'Lost'
  backup?: { ready_snapshots: number; last_successful_time?: string }
  binding?: { instance: string; target: VolumeTarget }
  binding_state: 'available' | 'bound' | 'removing' | 'pending' | 'unavailable'
  binding_message?: string
}

export interface VolumeCreate {
  name: string
  storage: string
  backups: boolean
}

export interface VClusterGroupCreate {
  name: string
  namespace: string
  role: 'view' | 'edit' | 'admin'
}

export interface Bucket {
  workspace: string
  bucket: string
  permission: string
  request_timestamp?: string | undefined
  grant_timestamp?: string | undefined
  denied_timestamp?: string | undefined
  isPending?: boolean
}

export interface BucketLifecycleRule {
  id?: string
  target: string
  mode: BucketLifecycleRuleMode
  min_age?: string | undefined
  at?: string | undefined
}

export interface Storage {
  available?: boolean
  buckets?: BucketNew[]
  credentials?: Record<string, unknown>
  bucket_access_requests?: Bucket[]
}

export interface Datalab {
  memberships?: Membership[]
  available?: boolean
  available_store_types?: StoreType[]
  stores?: Store[]
  vclusters?: VCluster[]
  volumes?: Volume[]
  endpoints?: { name: string; url?: string; ready: boolean }[]
  data?: { enabled: boolean; ready: boolean; read_only: boolean; url?: string }
  exports?: S3Export[]
  resource_version?: string
  connections?: Connection[]
  oauth2?: OAuth2Connection[]
}

export interface Workspace {
  name: string
  version: string
  status: WorkspaceStatus
  storage?: Storage
  datalab?: Datalab
  user?: WorkspaceUser
}

export interface BucketUI {
  bucket: string;
  discoverable: boolean
  lifecycle_rules?: BucketLifecycleRule[]
  requests: number
  grants: number
  isNew?: boolean
  isPending?: boolean
}

export interface BucketNew {
  name: string
  discoverable: boolean
  lifecycle_rules?: BucketLifecycleRule[]
  creation_timestamp?: string | undefined
}

export interface WorkspaceEditUI {
  name: string
  memberships: Membership[]
  buckets: BucketUI[]
  linked_buckets: Bucket[]
  storage_available: boolean
  datalab_available: boolean
  available_store_types: StoreType[]
  stores: Store[]
  vclusters: VCluster[]
  volumes: Volume[]
  exports: S3Export[]
  datalab_version?: string | undefined
}

export interface ExportSource {
  bucket: string
  prefix: string
}

export interface ExportCreate {
  name: string
  source: ExportSource
  public: boolean
  catalog_name?: string
}

export interface S3Export {
  name: string
  public: boolean
  ready: boolean
  state: 'preparing' | 'ready' | 'removing'
  source?: ExportSource
  catalog_name?: string
  http?: { ready: boolean; share_url?: string; catalog_url?: string }
  s3?: { ready: boolean; endpoint_url?: string; bucket: string; region?: string; signing_id?: string }
}

export interface WorkspaceEdit {
  add_memberships: Membership[]
  add_stores: Pick<Store, 'name' | 'type' | 'storage' | 'names' | 'backups'>[]
  add_buckets: BucketNew[]
  patch_bucket_access_requests?: Bucket[]
}

export interface WorkspaceListItem {
  name: string
  url: string
}

export interface WorkspaceOverview {
  is_admin: boolean
  username: string
  workspace_name_prefix: string
  workspaces_url: string
  compositions_url: string
  environments_url: string
  workspaces: WorkspaceListItem[]
}

export interface WorkspaceProviderChoices {
  provider: 'storage' | 'datalab'
  compositions: string[]
  composition: string
  environments: Record<string, string[]>
  environment_name: string
}

export interface WorkspaceCreate {
  preferred_name: string
  default_owner: string
  storage?: { composition: string; environment_name?: string }
  datalab?: { composition: string; environment_name?: string }
}
