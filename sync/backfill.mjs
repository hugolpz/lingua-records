#!/usr/bin/env node
/**
 * Deep backfill: streams the Lingua Libre recordings of Commons categories with
 * @hugolpz/lingualibre, parses each title, and writes one JSON object per line
 * (NDJSON) for `manage.py import_dump --type files`. See docs/files-database.md, Sync.
 *
 *   node sync/backfill.mjs --languages ppl,oci,que
 *   node sync/backfill.mjs --categories "Lingua Libre pronunciation-fra" --since 2026-11-01
 *   node sync/backfill.mjs --all                    # every language subcategory
 *
 * Logs in with the bot password of config.ini [wikimedia_bot] (or BOT_USERNAME /
 * BOT_PASSWORD) for 5,000 files per request; without one it runs anonymously (500).
 */

import { createWriteStream, mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'
import { login, logout, streamCategoryRecordings } from '@hugolpz/lingualibre'
import { COMMONS_API, ROOT, USER_AGENT, botCredentials, nowIso, toRow } from './common.mjs'

const PARENT_CATEGORY = 'Category:Lingua Libre pronunciation by language'
const DB_SOURCE = 'API/streamCategoryRecordings'

/** Names of the subcategories of a category, without `Category:`. */
async function listSubcategories(category) {
  const names = []
  let next = {}
  while (next) {
    const params = new URLSearchParams({
      action: 'query',
      list: 'categorymembers',
      cmtitle: category,
      cmtype: 'subcat',
      cmlimit: 'max',
      format: 'json',
      formatversion: '2',
      ...next,
    })
    const response = await fetch(`${COMMONS_API}?${params}`, { headers: { 'User-Agent': USER_AGENT } })
    if (!response.ok) throw new Error(`HTTP ${response.status} listing ${category}`)
    const data = await response.json()
    if (data.error) throw new Error(`API error ${data.error.code}: ${data.error.info}`)
    for (const member of data.query?.categorymembers ?? []) names.push(member.title.replace(/^Category:/, ''))
    next = data.continue ?? null
  }
  return names
}

async function main() {
  const { values } = parseArgs({
    options: {
      languages: { type: 'string' },
      categories: { type: 'string' },
      all: { type: 'boolean', default: false },
      since: { type: 'string' },
      total: { type: 'string' },
      output: { type: 'string' },
      anonymous: { type: 'boolean', default: false },
    },
  })

  let categories = []
  if (values.all) categories = await listSubcategories(PARENT_CATEGORY)
  if (values.languages) {
    categories.push(...values.languages.split(',').map((code) => `Lingua Libre pronunciation-${code.trim()}`))
  }
  if (values.categories) categories.push(...values.categories.split('|').map((name) => name.trim()))
  categories = [...new Set(categories.map((name) => name.replace(/^Category:/, '').replace(/_/g, ' ')))]
  if (!categories.length) {
    console.error('Give --languages ppl,oci,que, --categories "A|B" or --all')
    process.exit(2)
  }

  const day = new Date().toISOString().slice(0, 10)
  const output = values.output ?? join(ROOT, 'tmp', `backfill-${day}.ndjson`)
  mkdirSync(dirname(output), { recursive: true })

  const { username, password } = botCredentials()
  let highLimits = false
  let loggedIn = false
  if (!values.anonymous && username && password) {
    const session = await login({ username, password })
    loggedIn = true
    highLimits = session.highLimits
    console.error(`Logged in as ${session.username}; high limits: ${highLimits}`)
    if (!highLimits) console.error('Warning: no apihighlimits, 500 files per request')
  } else {
    console.error('Anonymous: 500 files per request (no bot credentials, or --anonymous)')
  }

  const out = createWriteStream(output, { encoding: 'utf8' })
  const seen = new Set()
  const counts = { written: 0, duplicates: 0, unparsed: 0, warnings: {} }
  const started = Date.now()
  try {
    for (const category of categories) {
      let inCategory = 0
      const stream = streamCategoryRecordings({
        categories: category,
        total: values.total ? Number(values.total) : 'all',
        ...(values.since ? { since: values.since } : {}),
      })
      for await (const file of stream) {
        if (seen.has(file.title)) {
          counts.duplicates++
          continue
        }
        seen.add(file.title)
        const row = toRow(file, category, nowIso(), DB_SOURCE)
        if (!row) {
          counts.unparsed++
          continue
        }
        for (const warning of row.parse_warnings) counts.warnings[warning] = (counts.warnings[warning] ?? 0) + 1
        if (!out.write(JSON.stringify(row) + '\n')) await new Promise((resolve) => out.once('drain', resolve))
        counts.written++
        if (++inCategory % 5000 === 0) console.error(`  ${category}: ${inCategory}…`)
      }
      console.error(`${category}: ${inCategory} recordings`)
    }
  } finally {
    await new Promise((resolve) => out.end(resolve))
    if (loggedIn) await logout()
  }

  const seconds = ((Date.now() - started) / 1000).toFixed(1)
  console.error(`Wrote ${counts.written} rows to ${output} in ${seconds} s`)
  console.error(`Skipped: ${counts.duplicates} in several categories, ${counts.unparsed} not parsed`)
  console.error(`Parse warnings: ${JSON.stringify(counts.warnings)}`)
  console.log(output)
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  main().catch((error) => {
    console.error(error.message)
    process.exit(1)
  })
}
