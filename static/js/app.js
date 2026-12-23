// Trips waiting to send, the offline message, installing and sharing
(() => {
    const account = document.querySelector('meta[name="account"]')?.content || '';
    const make = (tag, text = '', className = '') => {
        const element = document.createElement(tag);
        element.textContent = text;
        element.className = className;
        return element;
    };
    const plural = (count) => `${count} trip${count === 1 ? '' : 's'}`;

    // ---- trips waiting to send
    const panel = make('section', '', 'box-div waiting-trips');
    panel.hidden = true;
    let note = '';
    let firsts = [];
    let needsLogin = false;
    let sending = false;

    async function showTrips() {
        const trips = (await tripQueue.all()).filter((trip) => !trip.fields.account || trip.fields.account === account);
        try {
            await (trips.length ? navigator.setAppBadge?.(trips.length) : navigator.clearAppBadge?.());
        } catch (error) { /* not allowed, that's fine */ }

        panel.hidden = !trips.length && !note;
        const status = make('p', note, 'success');
        status.setAttribute('role', 'status');
        const firstList = make('ul', '', 'first-times');
        firsts.forEach((first) => firstList.append(make('li', first)));
        const news = firsts.length ? [status, firstList] : [status];
        if (!trips.length) {
            panel.replaceChildren(...news);
            return;
        }

        const list = make('ul');
        trips.forEach((trip) => {
            const { fields } = trip;
            const row = make('li');
            const details = make('div');
            details.append(
                make('strong', `${fields.start} to ${fields.end}`),
                make('small', [fields.date, fields.line === 'Other' ? fields.custom_line : fields.line, fields.number].filter(Boolean).join(', ')),
            );
            if (trip.problem) details.append(make('small', trip.problem, 'error'));
            row.append(details);

            if (trip.problem) {
                const fix = make('button', 'Fix');
                fix.type = 'button';
                fix.addEventListener('click', () => {
                    sessionStorage.setItem('tripDraft', JSON.stringify(fields));
                    location.href = `/log?mode=${encodeURIComponent(fields.mode)}&restore=1`;
                });
                row.append(fix);
            }
            const remove = make('button', 'Delete');
            remove.type = 'button';
            remove.addEventListener('click', async () => {
                if (!confirm(`Delete ${fields.start} to ${fields.end}? It hasn't been sent.`)) return;
                await tripQueue.remove(trip.key);
                showTrips();
            });
            row.append(remove);
            list.append(row);
        });

        panel.replaceChildren(make('h2', `${plural(trips.length)} waiting to send`), ...news);
        if (needsLogin || !account) {
            const login = make('a', 'Log in to send');
            login.href = '/login';
            const links = make('div', '', 'button-list');
            links.append(login);
            panel.append(links);
        } else if (trips.some((trip) => !trip.problem)) {
            panel.append(make('p', sending ? 'Sending...' : "They'll send when you're back online."));
        }
        panel.append(list);
    }

    const sentNote = (result) => {
        if (!result.sent) return;
        note = `${plural(result.sent)} sent`;
        firsts = result.firsts || [];
    };

    async function sendTrips() {
        if (!(await tripQueue.all()).length) return;
        navigator.storage?.persist?.().catch(() => {}); // asks the browser not to clear them
        if (navigator.onLine && account) {
            sending = true;
            await showTrips();
            try {
                const result = await tripQueue.send();
                needsLogin = result.login;
                sentNote(result);
            } finally {
                sending = false;
            }
        }
        await showTrips();
    }

    window.saveTripForLater = async (fields) => {
        await tripQueue.save(fields);
        const worker = await navigator.serviceWorker?.getRegistration();
        worker?.sync?.register('send-trips').catch(() => {});
        await showTrips();
    };

    // ---- no signal message
    const offline = make('p', "No signal, this page might be out of date", 'offline-note');
    offline.setAttribute('role', 'status');
    const showOffline = () => { offline.hidden = navigator.onLine; };

    // ---- installing
    const installed = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
    const isApple = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const showInstall = () => {
        const show = !installed && (window.installPrompt || isApple);
        document.querySelectorAll('.install-app').forEach((button) => { button.hidden = !show; });
    };
    async function install() {
        if (window.installPrompt) {
            const prompt = window.installPrompt;
            window.installPrompt = null; // it only works once
            prompt.prompt();
            await prompt.userChoice;
            showInstall();
        } else {
            alert('Tap the share button in your browser, then "Add to Home Screen".');
        }
    }

    // ---- sharing
    async function share(button) {
        const { title, text, url } = button.dataset;
        const data = { title, ...(text && { text }), ...(url && { url }) };
        try {
            if (navigator.share) {
                await navigator.share(data);
            } else {
                await navigator.clipboard.writeText(text || url);
                const label = button.textContent;
                button.textContent = 'Copied';
                setTimeout(() => { button.textContent = label; }, 2000);
            }
        } catch (error) {
            if (error.name !== 'AbortError') alert("Couldn't share it");
        }
    }

    document.addEventListener('click', (event) => {
        if (event.target.closest('.install-app button')) install();
        const button = event.target.closest('.share-button');
        if (button) share(button);
    });

    async function start() {
        const title = document.querySelector('body > h1');
        if (title) title.after(offline, panel);
        else document.querySelector('.navbar')?.after(offline);
        showOffline();
        showInstall();

        const link = new URL(location.href);
        const done = link.searchParams.get('done');
        if (done) await tripQueue.remove(done);
        if (done || link.searchParams.has('saved')) {
            link.searchParams.delete('done');
            link.searchParams.delete('saved');
            history.replaceState(null, '', link);
        }
        await showTrips();
        await sendTrips();
    }

    const quietly = (action) => () => action().catch((error) => console.error('Saved trips:', error));
    document.addEventListener('DOMContentLoaded', quietly(start));
    window.addEventListener('installready', showInstall);
    window.addEventListener('appinstalled', () => document.querySelectorAll('.install-app').forEach((button) => { button.hidden = true; }));
    window.addEventListener('offline', () => { showOffline(); quietly(showTrips)(); });
    window.addEventListener('online', () => { showOffline(); quietly(sendTrips)(); });
    document.addEventListener('visibilitychange', () => { if (!document.hidden) quietly(sendTrips)(); });
    navigator.serviceWorker?.addEventListener('message', (event) => {
        if (event.data?.type !== 'tripsSent') return;
        sentNote(event.data);
        quietly(showTrips)();
    });

    // save the main pages for when there's no signal
    window.addEventListener('load', async () => {
        if (!account || !navigator.onLine || !navigator.serviceWorker || navigator.connection?.saveData) return;
        let last = null;
        try { last = localStorage.getItem('lastMode'); } catch (error) { /* storage is off */ }
        const modes = [...new Set([last, 'victrain', 'victram', 'vicbus'].filter(Boolean))];
        const worker = await navigator.serviceWorker.ready;
        worker.active?.postMessage({
            type: 'getReady',
            pages: [...modes.map((mode) => `/log?mode=${encodeURIComponent(mode)}`), '/dashboard', '/view?table=true', '/travelmap', '/api/travelMap', '/fleet', '/stats'],
        });
    });
})();
