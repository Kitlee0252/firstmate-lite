// Register this plugin from the checkout used as the supervisor home.
import {fileURLToPath} from 'node:url'
import {resolve} from 'node:path'

const supervisorHome = resolve(fileURLToPath(new URL('../../', import.meta.url)))
const launcher = './bin/fml'

export default function activate(orca) {
  let opening = false
  async function launch() {
    if (opening) return 'Already opening the supervisor'
    opening = true
    try {
      const {workspaces} = await orca.host.call('workspace.list', {})
      const candidates = workspaces.filter(w => w.hostId === 'local' && w.path === supervisorHome)
      if (candidates.length !== 1) return 'Register exactly one local workspace at the supervisor home first'
      const {terminalId} = await orca.host.call('terminal.create', {
        workspaceId: candidates[0].id,
        title: 'Supervisor',
        command: launcher
      })
      const result = await orca.host.call('terminal.focus', {terminalId})
      return result.focused ? 'Supervisor' : 'Supervisor terminal created'
    } finally {
      opening = false
    }
  }
  orca.commands.register('fml.start', launch)
}
