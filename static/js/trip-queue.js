// Trips saved on this device until they can be sent. Used by the pages and the service worker.
self.tripQueue = (() => {
    const wrap = (request) => new Promise((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
    });

    async function store(mode, action) {
        const open = indexedDB.open('trackpulse', 1);
        open.onupgradeneeded = () => open.result.createObjectStore('trips', { keyPath: 'key' });
        const db = await wrap(open);
        try {
            const transaction = db.transaction('trips', mode);
            const done = new Promise((resolve, reject) => {
                transaction.oncomplete = resolve;
                transaction.onerror = transaction.onabort = () => reject(transaction.error);
            });
            const result = await wrap(action(transaction.objectStore('trips')));
            await done;
            return result;
        } finally {
            db.close();
        }
    }

    const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
    const get = (key) => store('readonly', (trips) => trips.get(key));
    const put = (trip) => store('readwrite', (trips) => trips.put(trip));
    const remove = (key) => store('readwrite', (trips) => trips.delete(key));
    const all = async () => (await store('readonly', (trips) => trips.getAll())).sort((a, b) => a.savedAt - b.savedAt);

    async function save(fields) {
        const trip = { ...fields };
        const now = new Date();
        trip.trip_key = trip.trip_key || newKey();
        // the server uses the day it gets the trip, which could be tomorrow
        trip.date = trip.date || [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((part) => String(part).padStart(2, '0')).join('-');
        await put({ key: trip.trip_key, fields: trip, savedAt: Date.now(), problem: '' });
        return trip.trip_key;
    }

    async function sendAll() {
        const result = { sent: 0, firsts: [], retry: false, login: false };
        for (const { key } of await all()) {
            const trip = await get(key); // it might have been deleted since
            if (!trip || trip.problem) continue;

            let response;
            try {
                response = await fetch('/api/addLog', { method: 'POST', body: new URLSearchParams(trip.fields), signal: AbortSignal.timeout(20000) });
            } catch (error) {
                result.retry = true;
                break;
            }

            if (response.ok) {
                await remove(key);
                result.sent += 1;
                result.firsts.push(...((await response.json().catch(() => null))?.firsts || []));
            } else if (response.status === 401) {
                result.login = true;
                break;
            } else if (response.status === 409) {
                await put({ ...trip, problem: 'More than one vehicle has that number' });
            } else if (response.status === 400) {
                await put({ ...trip, problem: (await response.text()).slice(0, 200) });
            } else if (response.status !== 403) { // 403 is a trip from another account, it stays until they log in
                result.retry = true;
            }
        }
        return result;
    }

    // one at a time, even with the site open in two tabs
    const send = () => ('locks' in navigator ? navigator.locks.request('send-trips', sendAll) : sendAll());

    return { all, get, save, remove, send, newKey };
})();
