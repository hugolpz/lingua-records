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

import { createWriteStream, existsSync, mkdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'
import {
  filenameToProperties,
  login,
  logout,
  streamCategoryRecordings,
} from '@hugolpz/lingualibre'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const PARENT_CATEGORY = 'Category:Lingua Libre pronunciation by language'
const COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
const USER_AGENT = 'lingua-records/0.1 (https://github.com/hugolpz/lingua-records)'
const DB_SOURCE = 'API/streamCategoryRecordings'

/** Reads an INI file as { section: { key: value } }, like Python's RawConfigParser. */
export function readIni(path) {
  const config = {}
  let section = null
  for (const raw of readFileSync(path, 'utf8').split(/\r?\n/)) {
    const line = raw.trim()
    if (!line || line.startsWith('#') || line.startsWith(';')) continue
    const header = line.match(/^\[(.+)\]$/)
    if (header) {
      section = header[1].trim()
      config[section] ??= {}
    } else if (section) {
      const eq = line.search(/[=:]/)
      if (eq > 0) config[section][line.slice(0, eq).trim().toLowerCase()] = line.slice(eq + 1).trim()
    }
  }
  return config
}

/** Bot credentials: environment variables first, then config.ini [wikimedia_bot]. */
function botCredentials() {
  const file = join(ROOT, 'config.ini')
  const bot = existsSync(file) ? readIni(file).wikimedia_bot ?? {} : {}
  return {
    username: process.env.BOT_USERNAME || bot.username || '',
    password: process.env.BOT_PASSWORD || bot.password || '',
  }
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

/** One NDJSON row, with the column names of the `records` table. */
export function toRow(file, category, readAt) {
  const title = file.title.replace(/^File:/, '')
  const properties = filenameToProperties(title, file.user ?? undefined)
  if (!properties) return null
  return {
    title,
    page_id: file.pageid,
    language_qid: properties.P407,
    iso639_3: properties.iso639_3,
    recordist: properties.P10893,
    locutor: properties.P10894,
    transcription: properties.P9533,
    qualifier: properties.qualifier,
    media_type: properties.P1163,
    parse_warnings: properties.warnings,
    last_uploader: file.user,
    // imageinfo gives the latest version only: first = last until the file history is read
    first_uploaded_at: file.timestamp,
    last_uploaded_at: file.timestamp,
    url: file.url,
    size: file.size,
    commons_category: category,
    db_source: DB_SOURCE,
    db_source_at: readAt,
  }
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
        const row = toRow(file, category, new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'))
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
