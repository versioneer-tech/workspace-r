<template>
  <div class="row items-center q-gutter-sm">
    <div class="text-body1 q-mb-sm">Members</div>
    <q-space/>
    <q-btn
      color="primary"
      flat
      no-caps
      class="q-mt-sm"
      @click="openMemberDialog"
      :disable="!canManageMembers || saving"
    >
      <q-icon name="add" class="q-mr-sm" />
      Add Member
    </q-btn>
  </div>

  <q-table
    class="my-sticky-header-table management-table-full-height"
    :rows="myMemberships"
    :columns="memberColumns"
    row-key="member"
    flat
    bordered
    :pagination="initialPagination"
    :rows-per-page-options="[0]"
    no-data-label="No members are configured."
  >

    <template v-slot:body-cell-role="props">
      <q-td :props="props">
        <q-select
          v-if="canManageMembers && props.row.role !== 'owner'"
          v-model="props.row.role"
          :options="roleOptions"
          outlined
          dense
          emit-value
          map-options
          hide-bottom-space
          :disable="saving"
          style="min-width: 160px"
        />
        <span v-else>
          {{ props.row.role }}
        </span>
      </q-td>
    </template>

  </q-table>

  <q-btn color="primary" no-caps label="Save" @click="createMembers()" style="margin-top: 5px" :loading="saving" :disable="!canManageMembers || !hasChanged" />

  <q-dialog v-model="memberDialogOpen" :persistent="saving">
    <q-card style="width: 480px; max-width: 95vw">
      <q-form @submit="createMembers({ member: memberName.trim(), role: memberRole, isNew: true })">
        <q-card-section class="text-h6">Add Member</q-card-section>
        <q-card-section class="q-gutter-md">
          <q-input v-model="memberName" label="Username" outlined dense autofocus :disable="saving"
            :rules="[value => memberNameError(value) || true]" />
          <q-select v-model="memberRole" :options="roleOptions" label="Role" outlined dense :disable="saving" />
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps label="Cancel" v-close-popup :disable="saving" />
          <q-btn type="submit" color="primary" no-caps label="Add Member" :loading="saving" :disable="!canManageMembers" />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>

</template>

<script setup lang="ts">
import {computed, ref, watch} from 'vue'
import type {QTableColumn} from 'quasar'
import {useQuasar} from 'quasar'
import type {Membership} from '@/models/models'
import {formatDate} from '@/services/common'
import {apiErrorMessage} from '@/services/apiErrors'
import {saveMembers} from '@/services/api'
import {useUserStore} from '@/stores/userStore'

const props = defineProps<{
  workspaceName: string,
  memberships: Membership[]
}>()


const $q = useQuasar()
const userStore = useUserStore()

const myMemberships = ref<Membership[]>([])
const initialMemberships = ref<Membership[]>([])
watch(
  () => props.memberships,
  (v) => {
    const cloned = v.map(m => ({ ...m }))
    myMemberships.value = cloned
    initialMemberships.value = cloned.map(m => ({ ...m }))
  },
  {immediate: true}
)

type MembershipRole = 'user' | 'admin'

const roleOptions: MembershipRole[] = ['user', 'admin']

type MembershipKey = string

function normalizeMemberships(list: Membership[]): MembershipKey[] {
  // Sort fields so row order does not mark the form as changed.
  return list
    .map(m => `${m.member}::${m.role}`)
    .sort()
}

const hasChanged = computed(() => {
  const a = normalizeMemberships(myMemberships.value)
  const b = normalizeMemberships(initialMemberships.value)

  if (a.length !== b.length) return true

  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return true
  }
  return false
})

const memberDialogOpen = ref(false)
const saving = ref(false)
const memberName = ref('')
const memberRole = ref<MembershipRole>('user')

const memberColumns: QTableColumn<Membership>[] = [
  {
    name: 'member',
    label: 'Member',
    field: 'member',
    align: 'left'
  },
  {
    name: 'role',
    label: 'Role',
    field: 'role',
    align: 'left'
  },
  {
    name: 'creation_timestamp',
    label: 'Created',
    field: (row) => row.creation_timestamp ? formatDate(row.creation_timestamp) : (row.isPending ? 'Pending' : ''),
    align: 'left',
  }
]

const initialPagination = {
  sortBy: '',
  descending: false,
  page: 0,
  rowsPerPage: 0
}

const canManageMembers = computed(() => userStore.canManageMembers)

function memberNameError(value: string): string {
  const name = value.trim()
  return !name ? 'Enter a username.'
    : myMemberships.value.some(member => member.member === name) ? 'Member already exists.' : ''
}

function openMemberDialog() {
  if (!canManageMembers.value || saving.value) return
  memberName.value = ''
  memberRole.value = 'user'
  memberDialogOpen.value = true
}

async function createMembers(added?: Membership) {
  if (!canManageMembers.value || saving.value || (added && memberNameError(added.member))) {
    return
  }

  const nowIso = new Date().toISOString()
  const rows = added ? [...myMemberships.value, added] : myMemberships.value

  const memberships = rows
    .filter(m => !!m.member)
    .filter(m => (String(m.role || '').toLowerCase() !== 'owner'))
    .map(m => ({
      member: m.member.trim(),
      role: (String(m.role || 'user').toLowerCase() as 'user' | 'admin'),
      creation_timestamp: m.creation_timestamp ?? nowIso,
    }))

  saving.value = true
  try {
    await saveMembers(props.workspaceName, memberships)
    myMemberships.value = rows.map(member => ({ ...member, isPending: !!(member.isPending || member.isNew), isNew: false }))
    initialMemberships.value = myMemberships.value.map(member => ({ ...member }))
    memberDialogOpen.value = false
    $q.notify({ type: 'positive', message: 'Members submitted.' })
  } catch (error) {
    $q.notify({ type: 'negative', message: `Could not save members: ${apiErrorMessage(error)}` })
  } finally {
    saving.value = false
  }
}


</script>
