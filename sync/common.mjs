/**
 * Helpers shared by the Node sync steps (backfill.mjs, live.mjs): config.ini, bot
 * credentials and the NDJSON row of a file, with the column names of `records`.
 */

import { existsSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { filenameToProperties } from '@hugolpz/lingualibre'

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
export const COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
export const USER_AGENT = 'lingua-records/0.1 (https://github.com/hugolpz/lingua-records)'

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
export function botCredentials() {
  const file = join(ROOT, 'config.ini')
  const bot = existsSync(file) ? readIni(file).wikimedia_bot ?? {} : {}
  return {
    username: process.env.BOT_USERNAME || bot.username || '',
    password: process.env.BOT_PASSWORD || bot.password || '',
  }
}

// As LINGUALIBRE_FILENAME in @hugolpz/lingualibre (not exported)
export const LINGUALIBRE_FILENAME = /^File:LL-Q\d+.*\.(wav|ogg|webm)$/i

/** Now, ISO 8601 UTC to the second. */
export function nowIso() {
  return new Date().toISOString().replace(/\.\d{3}Z$/, 'Z')
}

/** One NDJSON row, with the column names of the `records` table. */
export function toRow(file, category, readAt, dbSource) {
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
    db_source: dbSource,
    db_source_at: readAt,
  }
}
