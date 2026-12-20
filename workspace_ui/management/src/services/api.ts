import axios from 'axios'
import type { ExportCreate, S3Export, VClusterGroup, VClusterGroupCreate, Volume, VolumeBinding, VolumeCreate } from '@/models/models'
import type { Bucket, BucketNew, Membership, Store, Workspace, WorkspaceEdit } from '@/models/models'

export function saveMembers(workspaceName: string, memberships: Membership[]) {
  return saveWorkspace(workspaceName, { add_memberships: memberships })
}

export function saveStores(workspaceName: string, stores: Store[]) {
  return saveWorkspace(workspaceName, {
    add_stores: stores.map(({ name, type, storage, names, backups }) => ({
      name, type, storage, names: names ?? ['default'], backups: backups ?? false,
    })),
  })
}

export function saveBuckets(workspaceName: string, buckets: BucketNew[]) {
  return saveWorkspace(workspaceName, { add_buckets: buckets })
}

export function saveBucketAccessRequests(workspaceName: string, requests: Bucket[]) {
  return saveWorkspace(workspaceName, { patch_bucket_access_requests: requests })
}

async function saveWorkspace(workspaceName: string, update: Partial<WorkspaceEdit>) {
  const response = await axios.put<{ name: string }>(`/workspaces/${encodeURIComponent(workspaceName)}`, update)
  return response.data
}

export async function createVClusterGroup(workspaceName: string, instance: string, group: VClusterGroupCreate): Promise<VClusterGroup> {
  const response = await axios.post<VClusterGroup>(
    `/workspaces/${encodeURIComponent(workspaceName)}/vclusters/${encodeURIComponent(instance)}/groups`, group,
  )
  return response.data
}

export async function removeVClusterGroup(workspaceName: string, instance: string, name: string): Promise<void> {
  await axios.delete(`/workspaces/${encodeURIComponent(workspaceName)}/vclusters/${encodeURIComponent(instance)}/groups/${encodeURIComponent(name)}`)
}

export async function getWorkspaceForManagement(workspaceName: string): Promise<Workspace> {
  const response = await axios.get<Workspace>(`/workspaces/${encodeURIComponent(workspaceName)}`, {
    params: { view: 'management', resolve_connections: 'none' },
    headers: { Accept: 'application/json' },
  })
  return response.data
}

export async function createVolume(workspace: string, volume: VolumeCreate): Promise<Volume> {
  const response = await axios.post<Volume>(`/workspaces/${encodeURIComponent(workspace)}/volumes`, volume)
  return response.data
}

export async function createVolumeBinding(workspace: string, instance: string, binding: VolumeBinding): Promise<VolumeBinding> {
  const response = await axios.post<VolumeBinding>(
    `/workspaces/${encodeURIComponent(workspace)}/vclusters/${encodeURIComponent(instance)}/volume-bindings`, binding,
  )
  return response.data
}

export async function removeVolumeBinding(workspace: string, instance: string, name: string): Promise<void> {
  await axios.delete(`/workspaces/${encodeURIComponent(workspace)}/vclusters/${encodeURIComponent(instance)}/volume-bindings/${encodeURIComponent(name)}`)
}

export async function createExport(workspace: string, declaration: ExportCreate): Promise<S3Export> {
  const response = await axios.post<S3Export>(`/workspaces/${encodeURIComponent(workspace)}/exports`, declaration)
  return response.data
}

export async function removeExport(workspace: string, name: string, confirmationName: string, resourceVersion: string): Promise<void> {
  await axios.delete(`/workspaces/${encodeURIComponent(workspace)}/exports/${encodeURIComponent(name)}`, {
    data: { confirmation_name: confirmationName, resource_version: resourceVersion },
  })
}
