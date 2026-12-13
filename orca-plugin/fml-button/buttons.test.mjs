import test from 'node:test'
import assert from 'node:assert/strict'
import {dirname, resolve} from 'node:path'
import {fileURLToPath} from 'node:url'
import activate from './buttons.mjs'
const home = {id: 'home', hostId: 'local', path: resolve(dirname(fileURLToPath(import.meta.url)), '../..')}
const project = {id: 'repo', hostId: 'local', path: resolve(home.path, '../sample')}
const remote = {id: 'overseas', hostId: 'ssh:host', path: home.path}
function fixture(workspaces = [home, project, remote]) {
  const actions = {}, calls = []
  activate({commands: {register: (name, fn) => { actions[name] = fn }}, host: {call: async (name, args) => {
    if (name === 'workspace.list') return {workspaces}
    calls.push([name, args])
    if (name === 'terminal.create') return {terminalId: 'one'}
    if (name === 'terminal.focus') return {focused: true}
    throw Error(name)
  }}})
  return {actions, calls}
}
test('opens one local terminal in the supervisor home and focuses it, even on a double click', async () => {
  const {actions, calls} = fixture()
  await Promise.all([actions['fml.start'](), actions['fml.start']()])
  assert.deepEqual(calls.map(c => c[0]), ['terminal.create', 'terminal.focus'])
  assert.equal(calls[0][1].command, './bin/fml')
  assert.equal(calls[0][1].workspaceId, 'home')
  assert.equal(calls[1][1].terminalId, 'one')
})
test('refuses when the home workspace is missing, remote-only or duplicated', async () => {
  for (const choices of [[project], [remote], [home, home]]) {
    const {actions, calls} = fixture(choices)
    await actions['fml.start']()
    assert.deepEqual(calls, [])
  }
})
test('plugin files contain no machine-specific user paths', async () => {
  const {readFile, readdir} = await import('node:fs/promises')
  const dir = new URL('.', import.meta.url)
  for (const file of await readdir(dir, {withFileTypes: true})) {
    if (!file.isFile()) continue
    const source = await readFile(new URL(file.name, dir), 'utf8')
    assert.doesNotMatch(source, /\/(?:Users|home)\/[^/\s]+\//i, file.name)
  }
})
