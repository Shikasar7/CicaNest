'use strict'

// Node-only tests of pure helpers and local HTTP don't use Electron APIs. Requiring
// the npm package outside Electron would try to locate/download a desktop executable.
const Module = require('node:module')

module.exports = function withoutElectron(loadModule) {
  const load = Module._load
  Module._load = function (name, ...rest) {
    return name === 'electron' ? {} : load.call(this, name, ...rest)
  }
  try {
    return loadModule()
  } finally {
    Module._load = load
  }
}
