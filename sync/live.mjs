#!/usr/bin/env node
/**
 * Live stream of Lingua Libre changes on Commons, for `manage.py live_sync`, which runs
 * it and applies what it prints (docs/files-database.md, Sync). Reads Wikimedia
 * EventStreams `recentchange`, keeps the Commons file log events whose title matches
 * LINGUALIBRE_FILENAME, gets file info from the API (50 titles per request), parses
 * titles with @hugolpz/lingualibre and prints one operation per line (NDJSON):
 *
 *   {"op":"upsert","row":{…}}                      upload, overwrite, revert, restore
 *   {"op":"move","from":"LL-…","to":"…","row":{…}|null}   row null: no longer a recording
 *   {"op":"delete","title":"LL-…"}
 *   {"op":"position","event_at":"…","id":"…"}      every few seconds: everything before is printed
 *
 *   node sync/live.mjs --since 2026-12-19T22:00:00Z [--heartbeat 5]
 *
 * Reconnects by itself with Last-Event-ID. Messages go to stderr.
 */

import { parseArgs } from 'node:util'
import { COMMONS_API, LINGUALIBRE_FILENAME, USER_AGENT, nowIso, toRow } from './common.mjs'

const STREAM_URL = 'https://stream.wikimedia.org/v2/stream/recentchange'
const DB_SOURCE = 'EventStreams/recentchange'
const BATCH_TITLES = 50
const UPLOAD_ACTIONS = new Set(['upload', 'overwrite', 'revert'])

const log = (...args) => console.error(new Date().toISOString(), ...args)
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/** Writes one NDJSON line, waiting when stdout is full. */
async function emit(object) {
  if (!process.stdout.write(JSON.stringify(object) + '\n')) {
    await new Promise((resolve) => process.stdout.once('drain', resolve))
  }
}

/**
 * Server-sent events of a URL: yields { id, data } for each message. Throws when the
 * connection fails or ends, so that the caller reconnects with the last id.
 */
async function* serverSentEvents(url, lastEventId) {
  const headers = { Accept: 'text/event-stream', 'User-Agent': USER_AGENT }
  if (lastEventId) headers['Last-Event-ID'] = lastEventId
  const response = await fetch(url, { headers })
  if (!response.ok) throw new Error(`HTTP ${response.status} from EventStreams`)
  let buffer = ''
  let id = null
  let data = []
  for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
    buffer += chunk
    let newline
    while ((newline = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, newline).replace(/\r$/, '')
      buffer = buffer.slice(newline + 1)
      if (line === '') {
        if (data.length) yield { id, data: data.join('\n') }
        data = []
      } else if (line.startsWith('data:')) {
        data.push(line.slice(5).replace(/^ /, ''))
      } else if (line.startsWith('id:')) {
        id = line.slice(3).replace(/^ /, '')
      }
    }
  }
  throw new Error('EventStreams closed the connection')
}

/**
 * File info of titles (with File:), as streamCategoryRecordings gives it. Titles without
 * info (deleted, a redirect, or not yet visible right after the upload) are left out.
 */
async function fileInfo(titles) {
  const params = new URLSearchParams({
    action: 'query',
    prop: 'imageinfo',
    iiprop: 'timestamp|user|url|size',
    titles: titles.join('|'),
    format: 'json',
    formatversion: '2',
  })
  for (let attempt = 1; ; attempt++) {
    try {
      const response = await fetch(`${COMMONS_API}?${params}`, { headers: { 'User-Agent': USER_AGENT } })
      if (response.status === 429 || response.status >= 500) throw new Error(`HTTP ${response.status}`)
      const data = await response.json()
      if (data.error) throw new Error(`API error ${data.error.code}: ${data.error.info}`)
      const files = new Map()
      for (const page of data.query?.pages ?? []) {
        const info = page.imageinfo?.[0]
        if (page.missing || page.redirect || !info) continue
        files.set(page.title, {
          title: page.title,
          pageid: page.pageid,
          user: info.user,
          timestamp: info.timestamp,
          url: info.url,
          size: info.size,
        })
      }
      return files
    } catch (error) {
      if (attempt >= 5) throw error
      log(`file info: ${error.message}; retry ${attempt}`)
      await sleep(2000 * attempt)
    }
  }
}

/** Rows of titles, from the API; a second try a little later for files not visible yet. */
async function rowsOf(titles) {
  const files = await fileInfo(titles)
  const late = titles.filter((title) => !files.has(title))
  if (late.length) {
    await sleep(3000)
    for (const [title, file] of await fileInfo(late)) files.set(title, file)
  }
  const rows = new Map()
  for (const title of titles) {
    const file = files.get(title)
    if (!file) {
      log(`no file info, skipped: ${title}`)
      continue
    }
    const row = toRow(file, null, nowIso(), DB_SOURCE)
    if (row) rows.set(title, row)
  }
  return rows
}

async function main() {
  const { values } = parseArgs({
    options: {
      since: { type: 'string' },
      heartbeat: { type: 'string', default: '5' },
    },
  })
  const heartbeatMs = Number(values.heartbeat) * 1000
  let lastEventId = null
  let position = null // { event_at, id } of the last event read
  let lastBeat = Date.now()
  const pending = [] // titles (with File:) to upsert, in order
  const counts = { upsert: 0, move: 0, delete: 0 }

  async function flushPending() {
    while (pending.length) {
      const titles = [...new Set(pending.splice(0, BATCH_TITLES))]
      for (const row of (await rowsOf(titles)).values()) {
        await emit({ op: 'upsert', row })
        counts.upsert++
      }
    }
  }

  async function handle(event) {
    if (event.wiki !== 'commonswiki' || event.type !== 'log' || event.namespace !== 6) return
    const title = event.title
    if (event.log_type === 'upload' && UPLOAD_ACTIONS.has(event.log_action)) {
      if (LINGUALIBRE_FILENAME.test(title)) pending.push(title)
      if (pending.length >= BATCH_TITLES) await flushPending()
    } else if (event.log_type === 'move') {
      const target = event.log_params?.target
      if (!target || !(LINGUALIBRE_FILENAME.test(title) || LINGUALIBRE_FILENAME.test(target))) return
      await flushPending() // keep the order of operations
      const row = LINGUALIBRE_FILENAME.test(target) ? ((await rowsOf([target])).get(target) ?? null) : null
      await emit({ op: 'move', from: title.replace(/^File:/, ''), to: target.replace(/^File:/, ''), row })
      counts.move++
    } else if (event.log_type === 'delete' && LINGUALIBRE_FILENAME.test(title)) {
      if (event.log_action === 'delete') {
        await flushPending()
        await emit({ op: 'delete', title: title.replace(/^File:/, '') })
        counts.delete++
      } else if (event.log_action === 'restore') {
        pending.push(title)
      }
    }
  }

  for (let failures = 0; ; ) {
    const url = lastEventId || !values.since ? STREAM_URL : `${STREAM_URL}?since=${encodeURIComponent(values.since)}`
    log(lastEventId ? 'reconnecting from the last event' : `connecting${values.since ? ` since ${values.since}` : ''}`)
    try {
      for await (const message of serverSentEvents(url, lastEventId)) {
        failures = 0
        let event
        try {
          event = JSON.parse(message.data)
        } catch {
          continue
        }
        if (event.meta?.domain === 'canary') continue
        await handle(event)
        lastEventId = message.id ?? lastEventId
        if (event.meta?.dt) position = { event_at: event.meta.dt, id: lastEventId }
        if (position && Date.now() - lastBeat >= heartbeatMs) {
          await flushPending() // the position covers everything printed before it
          await emit({ op: 'position', ...position })
          lastBeat = Date.now()
        }
      }
    } catch (error) {
      failures++
      const wait = Math.min(60, 2 ** Math.min(failures, 6))
      log(`${error.message}; ${JSON.stringify(counts)} so far; retry in ${wait} s`)
      await sleep(wait * 1000)
    }
  }
}

process.stdout.on('error', (error) => {
  if (error.code === 'EPIPE') process.exit(0) // live_sync stopped reading
  throw error
})

main().catch((error) => {
  log(error.stack || error.message)
  process.exit(1)
})
