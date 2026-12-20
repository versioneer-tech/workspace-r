<template>
  <div v-if="endpoint || downloadName" class="q-px-md q-pb-md">
    <div class="vcluster-endpoint">
      <span v-if="endpoint" class="text-caption">{{ endpoint }}</span>
      <q-btn v-if="downloadName" flat round dense size="sm" icon="content_copy" aria-label="Copy kubectl command" @click="copy">
        <q-tooltip>Copy kubectl command</q-tooltip>
      </q-btn>
    </div>
    <p v-if="downloadName && tokenScope" class="text-caption q-mt-xs q-mb-none">
      <a href="https://workspace-r.versioneer.at/latest/workspace-tokens/#agent-access" target="_blank" rel="noopener noreferrer">Obtain an access token</a>
      for scope <code>{{ tokenScope }}</code>. Save the raw token in a private file and replace
      <code>{{ tokenFilePlaceholder }}</code> in the command with that file's path.
    </p>
  </div>
</template>

<script setup lang="ts">
import { copyToClipboard, useQuasar } from 'quasar'

const props = defineProps<{ endpoint?: string | undefined; downloadName?: string | undefined; tokenScope?: string | undefined }>()
const $q = useQuasar()
const tokenFilePlaceholder = '/path/to/profile.token'

async function copy() {
  if (!props.downloadName) return
  const kubectl = `kubectl --kubeconfig ./${props.downloadName} get pods`
  const command = props.tokenScope ? `DATALAB_ACCESS_TOKEN_FILE="${tokenFilePlaceholder}" ${kubectl}` : kubectl
  try {
    await copyToClipboard(command)
    $q.notify({ type: 'positive', color: 'green-9', message: 'kubectl command copied.' })
  } catch {
    $q.notify({ type: 'negative', message: 'Could not copy the kubectl command.' })
  }
}
</script>

<style scoped>
.vcluster-endpoint {
  display: flex;
  align-items: center;
  gap: 4px;
}

.vcluster-endpoint > span {
  min-width: 0;
  overflow-wrap: anywhere;
}

.vcluster-endpoint .q-btn {
  flex: none;
}
</style>
