#!/usr/bin/env node
/**
 * Deep backfill: streams the Lingua Libre recordings of Commons categories with
 * @hugolpz/lingualibre, parses each title, and writes one JSON object per line
 * (NDJSON) for `manage.py import_dump --type files`. See docs/files-database.md, Sync.
 *
 *   node sync/backfill.mjs --languages ppl,oci,que
 *   node sync/backfill.mjs --categories "Lingua Libre pronunciation-fra" --since 2026-11-01
 *   node sync/backfill.mjs --all                    # every language subcategory
 *   node sync/backfill.mjs --all --resume --output tmp/backfill.ndjson   # after a failure
 *
 * A category that fails (network error, HTTP 5xx) is read again from its start, up to
 * 5 times; titles already written are skipped. With --resume, the titles of the output
 * file are skipped, the categories it already has are not read again (except the last
 * one, which may be partial), and new rows are appended.
 *
 * Logs in with the bot password of config.ini [wikimedia_bot] (or BOT_USERNAME /
 * BOT_PASSWORD) for 5,000 files per request; without one it runs anonymously (500).
 */

import { createReadStream, createWriteStream, existsSync, mkdirSync } from 'node:fs'
import { createInterface } from 'node:readline'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'
import { login, logout, streamCategoryRecordings } from '@hugolpz/lingualibre'
import { COMMONS_API, ROOT, USER_AGENT, botCredentials, nowIso, toRow } from './common.mjs'

const PARENT_CATEGORY = 'Category:Lingua Libre pronunciation by language'
const DB_SOURCE = 'API/streamCategoryRecordings'
const CATEGORY_ATTEMPTS = 5

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/** Titles and categories already in an output file, for --resume. */
async function readOutput(path) {
  const titles = new Set()
  const categories = []
  const lines = createInterface({ input: createReadStream(path, { encoding: 'utf8' }), crlfDelay: Infinity })
  for await (const line of lines) {
    if (!line.trim()) continue
    let row
    try {
      row = JSON.parse(line)
    } catch {
      continue // a line cut by the failure
    }
    titles.add(`File:${row.title}`)
    if (row.commons_category && categories.at(-1) !== row.commons_category) categories.push(row.commons_category)
  }
  return { titles, categories }
}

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
      resume: { type: 'boolean', default: false },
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

  let seen = new Set()
  let done = new Set()
  if (values.resume && existsSync(output)) {
    const previous = await readOutput(output)
    seen = previous.titles
    done = new Set(previous.categories.slice(0, -1)) // the last one may be partial
    console.error(`Resuming: ${seen.size} titles and ${done.size} complete categories in ${output}`)
  }
  const out = createWriteStream(output, { encoding: 'utf8', flags: values.resume ? 'a' : 'w' })
  const counts = { written: 0, duplicates: 0, unparsed: 0, resumed: 0, warnings: {} }
  const started = Date.now()
  try {
    for (const category of categories) {
      if (done.has(category)) continue
      let inCategory = 0
      const mine = new Set() // titles of this category, to tell a retry from a duplicate
      for (let attempt = 1; ; attempt++) {
        try {
          const stream = streamCategoryRecordings({
            categories: category,
            total: values.total ? Number(values.total) : 'all',
            ...(values.since ? { since: values.since } : {}),
          })
          for await (const file of stream) {
            if (seen.has(file.title)) {
              if (!mine.has(file.title)) counts[values.resume && attempt === 1 ? 'resumed' : 'duplicates']++
              continue
            }
            seen.add(file.title)
            mine.add(file.title)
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
          break
        } catch (error) {
          if (attempt >= CATEGORY_ATTEMPTS) throw new Error(`${category}: ${error.message} (${attempt} attempts)`)
          const wait = 15 * attempt
          console.error(`  ${category}: ${error.message}; reading it again in ${wait} s (attempt ${attempt + 1})`)
          await sleep(wait * 1000)
        }
      }
      console.error(`${category}: ${inCategory} recordings`)
    }
  } finally {
    await new Promise((resolve) => out.end(resolve))
    if (loggedIn) await logout()
  }

  const seconds = ((Date.now() - started) / 1000).toFixed(1)
  console.error(`Wrote ${counts.written} rows to ${output} in ${seconds} s`)
  console.error(
    `Skipped: ${counts.duplicates} in several categories, ${counts.unparsed} not parsed, ${counts.resumed} already in the file`,
  )
  console.error(`Parse warnings: ${JSON.stringify(counts.warnings)}`)
  console.log(output)
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  main().catch((error) => {
    console.error(error.message)
    process.exit(1)
  })
}
