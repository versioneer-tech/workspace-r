import type { StoreType, UserPermission, VCluster } from '../models/models'

export type ManagementTab = 'members' | 'buckets' | 'bucketRequests' | 'stores' | 'volumes' | 'vclusters' | 'exports'

export function availableManagementTabs(
  permissions: readonly UserPermission[],
  storageAvailable: boolean,
  datalabAvailable: boolean,
  storeTypes: readonly StoreType[],
  vclusters: readonly VCluster[],
): ManagementTab[] {
  const tabs: ManagementTab[] = []
  if (datalabAvailable && permissions.includes('VIEW_MEMBERS')) tabs.push('members')
  if (storageAvailable && permissions.includes('VIEW_BUCKETS')) tabs.push('buckets', 'bucketRequests')
  if (datalabAvailable && storeTypes.length > 0 && permissions.includes('VIEW_STORES')) tabs.push('stores')
  if (datalabAvailable && permissions.includes('VIEW_VOLUMES')) tabs.push('volumes')
  if (datalabAvailable && permissions.includes('VIEW_EXPORTS')) tabs.push('exports')
  if (datalabAvailable && vclusters.length > 0 && permissions.includes('VIEW_VCLUSTERS')) tabs.push('vclusters')
  return tabs
}
