// Keeps pages you've opened for when there's no signal, and saves trips that couldn't be sent
importScripts('/static/js/trip-queue.js')

const PAGES = 'trackpulse-pages-1'
const FILES = 'trackpulse-files-1'
const OFFLINE_PAGE = '/static/offline.html'
const MAX_PAGES = 40
const DAY = 24 * 60 * 60 * 1000

const SAVED_PAGES = /^\/(dashboard|log|log\/\d+|view|stats|stats\/[^/]+\/[^/]+|fleet|travelmap|wrapped|recap|friends|leaderboard|user\/\d+|@\w+)$/
const SAVED_DATA = /^\/api\/travelMap$/
const LIBRARIES = ['unpkg.com', 'cdnjs.cloudflare.com', 'cdn.jsdelivr.net']
// these only make sense right after something happened
const ONE_TIME = ['message', 'error', 'restore', 'saved', 'done', 'logged', 'from', 'to', 'route', 'day']

let logins = 0 // goes up on login and logout, so a slow page can't be saved after

const wait = (ms) => new Promise(resolve => setTimeout(resolve, ms))

self.addEventListener('install', event => {
    event.waitUntil(caches.open(FILES)
        .then(cache => cache.add(new Request(OFFLINE_PAGE, { cache: 'reload' })))
        .then(() => self.skipWaiting()))
})

self.addEventListener('activate', event => {
    event.waitUntil(caches.keys()
        .then(keys => Promise.all(keys.filter(key => key !== PAGES && key !== FILES).map(key => caches.delete(key))))
        .then(() => self.clients.claim()))
})

function pageKey(url) {
    const key = new URL(url)
    key.hash = ''
    ONE_TIME.forEach(name => key.searchParams.delete(name))
    return key.href
}

async function clearPages() {
    logins += 1
    await caches.delete(PAGES)
}

async function savePage(url, response, login) {
    if (!response.ok || response.type !== 'basic' || login !== logins) return
    const cache = await caches.open(PAGES)
    await cache.put(pageKey(url), response)
    if (login !== logins) return caches.delete(PAGES)

    const extra = (await cache.keys()).filter(({ url }) => {
        const { pathname, search } = new URL(url)
        return !/^\/(log|dashboard|travelmap|api\/travelMap)$/.test(pathname) && pathname + search !== '/view?table=true'
    })
    await Promise.all(extra.slice(0, Math.max(0, extra.length - MAX_PAGES)).map(key => cache.delete(key)))
}

const findPage = async (url) => (await caches.open(PAGES)).match(pageKey(url), { ignoreVary: true })

async function openPage(event, url) {
    const { request } = event
    if (url.pathname === '/logout' || url.pathname === '/callback') {
        await clearPages()
    }
    const canSave = SAVED_PAGES.test(url.pathname)
    const oneTime = ONE_TIME.some(name => url.searchParams.has(name))
    const login = logins

    const network = fetch(request).then(response => {
        if (canSave && response.type === 'opaqueredirect') event.waitUntil(clearPages()) // logged out
        else if (canSave && !oneTime) event.waitUntil(savePage(url, response.clone(), login).catch(console.error))
        return response
    })
    const saved = canSave ? await findPage(url).catch(() => undefined) : undefined
    try {
        // don't sit on a blank screen when the signal is really bad
        const response = saved ? await Promise.race([network, wait(8000)]) : await network
        if (response) return response
        event.waitUntil(network.catch(() => {}))
        return saved
    } catch (error) {
        return saved || caches.match(OFFLINE_PAGE)
    }
}

async function submitTrip(event) {
    const { request } = event
    const copy = request.clone()
    try {
        const network = fetch(request)
        const response = await Promise.race([network, wait(12000)])
        if (response) return response
        event.waitUntil(network.catch(() => {}))
    } catch (error) { /* no signal */ }

    // if it did get through after all, the server knows the trip's key and won't add it twice
    const fields = Object.fromEntries(await copy.formData())
    const back = new URL('/log', self.location.origin)
    back.searchParams.set('mode', fields.mode || 'victrain')
    try {
        await tripQueue.save(fields)
        back.searchParams.set('saved', '1')
        self.registration.sync?.register('send-trips').catch(() => {})
    } catch (error) {
        back.searchParams.set('error', "No signal and your phone couldn't save the trip. Try again when you have internet.")
    }
    return Response.redirect(back.href, 303)
}

async function openFile(event, url) {
    const { request } = event
    const cache = await caches.open(FILES)
    const saved = await cache.match(request.url, { ignoreVary: true })
    const library = url.origin !== self.location.origin
    if (saved && !library && url.searchParams.has('v')) return saved // the link changes when the file does

    const network = (library
        ? fetch(request.url, { mode: 'cors', credentials: 'omit' }).catch(() => fetch(request))
        : fetch(request)
    ).then(response => {
        if (response.status === 200 && response.type !== 'opaque') {
            event.waitUntil(saveFile(cache, request.url, response.clone()).catch(console.error))
        }
        return response
    })
    if (saved && library) {
        event.waitUntil(network.catch(() => {}))
        return saved
    }
    return network.catch(error => {
        if (saved) return saved
        throw error
    })
}

async function saveFile(cache, link, response) {
    await cache.put(link, response)
    const { pathname, origin, href } = new URL(link)
    const old = (await cache.keys()).filter(({ url }) => url !== href && new URL(url).pathname === pathname && new URL(url).origin === origin)
    await Promise.all(old.map(key => cache.delete(key)))
}

async function openData(event, url) {
    const login = logins
    try {
        const response = await fetch(event.request)
        event.waitUntil(savePage(url, response.clone(), login).catch(console.error))
        return response
    } catch (error) {
        const saved = await findPage(url)
        if (saved) return saved
        throw error
    }
}

self.addEventListener('fetch', event => {
    const { request } = event
    const url = new URL(request.url)
    const ours = url.origin === self.location.origin

    if (request.mode === 'navigate') {
        if (request.method === 'GET') event.respondWith(openPage(event, url))
        else if (request.method === 'POST' && url.pathname === '/log/submit') event.respondWith(submitTrip(event))
    } else if (request.method === 'GET' && !request.headers.has('range')) {
        if (ours ? url.pathname.startsWith('/static/') : LIBRARIES.includes(url.hostname)) event.respondWith(openFile(event, url))
        else if (ours && SAVED_DATA.test(url.pathname)) event.respondWith(openData(event, url))
    }
})

// saves the main pages and what they need, so they work even if you haven't opened them
async function getReady(pages) {
    const files = await caches.open(FILES)
    for (const page of pages) {
        const url = new URL(page, self.location.origin)
        const saved = await findPage(url)
        if (saved && Date.now() - Date.parse(saved.headers.get('date')) < DAY) continue

        const login = logins
        const response = await fetch(url, { redirect: 'manual' })
        if (!response.ok) return
        const text = (response.headers.get('content-type') || '').includes('html') ? await response.clone().text() : ''
        await savePage(url, response, login)

        for (const [, link] of text.matchAll(/(?:src|href)=["']([^"'#]+)["']/g)) {
            const file = new URL(link.replaceAll('&amp;', '&'), self.location.origin)
            const wanted = file.origin === self.location.origin ? file.pathname.startsWith('/static/') : LIBRARIES.includes(file.hostname)
            if (!wanted || await files.match(file.href, { ignoreVary: true })) continue
            const found = await fetch(file.href, { mode: 'cors', credentials: 'omit' }).catch(() => null)
            if (found && found.ok) await saveFile(files, file.href, found)
        }
    }
}

self.addEventListener('message', event => {
    if (event.data?.type === 'getReady') event.waitUntil(getReady(event.data.pages).catch(() => {}))
})

self.addEventListener('sync', event => {
    if (event.tag !== 'send-trips') return
    event.waitUntil(tripQueue.send().then(async result => {
        const pages = await self.clients.matchAll({ type: 'window' })
        pages.forEach(page => page.postMessage({ type: 'tripsSent', sent: result.sent, firsts: result.firsts }))
        const left = (await tripQueue.all()).length
        await (left ? self.navigator.setAppBadge?.(left) : self.navigator.clearAppBadge?.())?.catch(() => {})
        if (result.retry) throw new Error('some trips still need sending') // makes the browser try again later
    }))
})
