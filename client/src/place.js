// Which place the person is in: the main contest (party 1) or one watch party.
//
// A place shows in the address as `#/p/<id>/...` ("#/..." alone is the main contest, as it has always been) and in
// the API as `/api/parties/<id>/...` for everything that belongs to one place (the rating screens and the host's
// pages); the old `/api/...` addresses are the main contest. The pages are written once, with the main contest's
// addresses; `link` and `api` turn them into the right place's addresses.
import { createContext, useContext } from 'react'

export const MAIN = 1

// Defaults make the pieces usable on their own (the main contest, a site admin).
export const PlaceContext = createContext({
  party: MAIN, name: 'Main contest', isMain: true, closed: false, roles: [], isSiteAdmin: false, isHost: false,
  judgingEnabled: true, link: (h) => h, api: (p) => p,
})

export const usePlace = () => useContext(PlaceContext)

// '#/films' -> '#/p/3/films'; '#/' or '' -> '#/p/3'. The main contest's addresses are left alone.
export function hashFor(party, hash) {
  if (!party || party === MAIN) return hash
  const rest = (hash || '').replace(/^#\/?/, '')
  return rest ? `#/p/${party}/${rest}` : `#/p/${party}`
}

// The API paths that belong to one place. Everything else (/api/me, /api/admin/users, the database, ...) is site-wide.
const PLACE_API = /^\/api\/(admin\/(progress|distribute|assignments|rankings|judges-pool|results|ratings\.csv|notifications|settings|activity|honorable-mentions)|me\/(films|results|honorable-mention)|films\/)/

// '/api/admin/progress' -> '/api/parties/3/admin/progress'
export function apiFor(party, path) {
  if (!party || party === MAIN || !PLACE_API.test(path)) return path
  return path.replace(/^\/api\//, `/api/parties/${party}/`)
}

// Split a hash like '#/p/3/admin/people' into { party: 3, rest: 'admin/people' } (party is null when it names none).
export function splitHash(hash) {
  const h = (hash || '').replace(/^#\/?/, '')
  const m = /^p\/(\d+)(?:\/(.*))?$/.exec(h)
  if (!m) return { party: null, rest: h }
  return { party: Number(m[1]), rest: m[2] || '' }
}
