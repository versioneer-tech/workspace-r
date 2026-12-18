import { Document, isMap, isScalar, isSeq, parseDocument, Scalar, visit } from 'yaml'

const yamlSpecialCharacters = /[\u0085\u2028\u2029\ufeff]/g

export function formatKubeconfig(payload: string): string {
  try {
    const config = JSON.parse(payload)
    if (config?.apiVersion !== 'v1' || config?.kind !== 'Config') return payload
  } catch {
    return payload
  }

  // Keep large integers in extension fields out of JavaScript's Number representation.
  const json = parseDocument(payload, { schema: 'json', intAsBigInt: true })
  if (json.errors.length) return payload

  const yaml = new Document(json.toJS(), { compat: 'yaml-1.1' })
  const users = yaml.get('users', true)
  if (isSeq(users)) {
    for (const user of users.items) {
      const exec = isMap(user) ? user.getIn(['user', 'exec'], true) : undefined
      if (!isMap(exec) || exec.get('command') !== 'python3') continue
      const args = exec.get('args', true)
      if (!isSeq(args)) continue
      const codeFlag = args.items.findIndex((arg) => isScalar(arg) && arg.value === '-c')
      if (codeFlag < 0) continue
      const source = args.items[codeFlag + 1]
      if (isScalar(source) && typeof source.value === 'string') source.type = Scalar.BLOCK_LITERAL
    }
  }

  visit(yaml, {
    Scalar(_key, scalar) {
      if (typeof scalar.value === 'string' && (scalar.value === '<<' || scalar.value.search(yamlSpecialCharacters) >= 0)) {
        scalar.type = Scalar.QUOTE_DOUBLE
      }
    },
  })

  // Escape Unicode line separators and BOMs inside the quoted scalars for kubectl.
  return yaml.toString({ lineWidth: 0 }).replace(yamlSpecialCharacters, (char) =>
    '\\u' + char.charCodeAt(0).toString(16).padStart(4, '0'))
}
