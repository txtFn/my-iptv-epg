const assert = require('node:assert/strict')
const dayjs = require('dayjs')

dayjs.extend(require('dayjs/plugin/utc'))

const config = require(
  '../../sites/i.mjh.nz/i.mjh.nz.config.js'
)

function programme(start, stop, title) {
  return `<programme channel="fixture"
    start="${start}" stop="${stop}">
    <title>${title}</title>
    <desc>Test fixture</desc>
    <category>Test</category>
  </programme>`
}

const content = '<tv>' +
  programme(
    '20261201000000 +0000',
    '20261201003000 +0000',
    'Midnight'
  ) +
  programme(
    '20261201233000 +0000',
    '20261202000000 +0000',
    'Late'
  ) +
  programme(
    '20261202000000 +0000',
    '20261202003000 +0000',
    'Next day'
  ) + '</tv>'

const channel = {
  site_id: 'synthetic/epg#fixture'
}

function titles(date) {
  return config.parser({
    content,
    channel,
    date: dayjs.utc(date)
  }).map(p => p.title)
}

assert.deepEqual(
  titles('2026-12-01T00:00:00Z'),
  ['Midnight', 'Late']
)

assert.deepEqual(
  titles('2026-12-02T00:00:00Z'),
  ['Next day']
)

console.log('MIDNIGHT BOUNDARY TEST PASSED')
