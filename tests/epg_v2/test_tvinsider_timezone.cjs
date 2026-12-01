const assert = require('node:assert/strict')
const { spawnSync } = require('node:child_process')

if (!process.argv.includes('--child')) {
  for (const zone of ['UTC', 'Asia/Manila', 'America/Chicago']) {
    const result = spawnSync(
      process.execPath,
      [__filename, '--child'],
      {
        env: { ...process.env, TZ: zone },
        stdio: 'inherit'
      }
    )

    assert.equal(result.status, 0)
  }

  console.log('ALL TIMEZONE REGRESSION TESTS PASSED')
  process.exit(0)
}

const provider = require(
  '../../sites/tvinsider.com/tvinsider.com.config.js'
)

const dayjs = require('dayjs')

const samples = [
  ['2026-12-01', '12:00 AM', '2026-12-01T05:00:00.000Z'],
  ['2026-12-01', '12:30 AM', '2026-12-01T05:30:00.000Z'],
  ['2026-12-01', '1:00 AM', '2026-12-01T06:00:00.000Z'],
  ['2026-12-01', '12:00 PM', '2026-12-01T17:00:00.000Z'],
  ['2026-07-01', '12:30 AM', '2026-07-01T04:30:00.000Z'],
  ['2026-07-01', '1:00 AM', '2026-07-01T05:00:00.000Z']
]

for (const [date, time, expected] of samples) {
  const day = dayjs.utc(date)

  const html = `
    <div id="${day.format('MM-DD-YYYY')}"></div>
    <div>
      <a>
        <time>${time}</time>
        <h3>Test programme</h3>
      </a>
    </div>
  `

  const programs = provider.parser({
    content: html,
    date: day
  })

  assert.equal(programs.length, 1)

  assert.equal(
    programs[0].start.toISOString(),
    expected
  )

  assert.equal(
    programs[0].stop.valueOf() -
    programs[0].start.valueOf(),
    1800000
  )

  console.log(
    'PASS:', process.env.TZ,
    date, time, '->', expected
  )
}
