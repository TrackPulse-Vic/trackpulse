// Train photos from victorianrailphotos.com
// Use <div class="vehicle-photo" data-mode data-number data-type></div>, add data-gallery for the big version
const vehiclePhotos = (() => {
    const SITE = 'https://victorianrailphotos.com';
    const MAX_PHOTOS = 12;
    const waiting = new Map();

    const tidy = (text) => (text || '').toLowerCase().replace(/[^a-z0-9]/g, '');
    const imageURL = (photo, size) => `${SITE}/api/image/${photo.kind}/${photo.id}?tier=${size}`;
    const pageURL = (photo) => `${SITE}/photos/${photo.kind}/${photo.id}`;

    // the live map sends V/Line numbers as V2235 and HCMTs as 9021M
    const liveNumber = (number) => number.split('-')
        .map((part) => part.replace(/^[VS](?=\d)/, '').replace(/^(9\d{3})M$/, '$1')).join('-');

    async function load(url) {
        try {
            const saved = sessionStorage.getItem(`photos:${url}`);
            if (saved) return JSON.parse(saved);
        } catch (error) { /* storage can be turned off */ }

        if (!waiting.has(url)) {
            waiting.set(url, fetch(url).then(async (response) => {
                // 404 means there are no photos
                if (!response.ok && response.status !== 404) throw new Error(`photos ${response.status}`);
                const data = await response.json();
                try { sessionStorage.setItem(`photos:${url}`, JSON.stringify(data)); } catch (error) { /* full or off */ }
                return data;
            }).finally(() => waiting.delete(url)));
        }
        return waiting.get(url);
    }

    async function find(mode, number, type) {
        number = (number || '').trim();
        if (!number || tidy(number) === 'unknown') return [];

        const kind = { victram: 'tram', vicbus: 'bus' }[mode] || (/train$/.test(mode) ? 'train' : null);
        if (!kind) return [];

        const name = encodeURIComponent(number);
        const data = await load(kind === 'train' ? `${SITE}/api/photos/${name}?set=true` : `/api/photos/${kind}/${name}`);
        const carriages = data.carriages || [{ carriage: number, photos: data.photos }];

        let photos = [];
        const seen = new Set();
        carriages.forEach(({ carriage, photos: list }) => (list || []).forEach((photo) => {
            if (seen.has(photo.id)) return;
            seen.add(photo.id);
            photos.push({ id: photo.id, type: photo.type, featured: photo.featured, photographer: photo.photographer, kind, carriage });
        }));

        // different trains can have the same number, so the type has to match
        if (kind === 'train') {
            let wanted = tidy(type);
            if (wanted === 'unknown') wanted = '';
            if (!wanted && mode !== 'victrain') return [];
            if (!wanted) {
                const count = {};
                photos.forEach((photo) => { count[tidy(photo.type)] = (count[tidy(photo.type)] || 0) + 1; });
                wanted = Object.keys(count).sort((a, b) => count[b] - count[a])[0];
            }
            photos = photos.filter((photo) => tidy(photo.type) === wanted);
        }
        return photos.sort((a, b) => (b.featured || 0) - (a.featured || 0) || b.id - a.id);
    }

    function picture(photo, size) {
        const image = document.createElement('img');
        image.src = imageURL(photo, size);
        image.alt = `${photo.type || ''} ${photo.carriage}`.trim();
        return image;
    }

    // so photographers get their views counted
    const viewed = new Set();
    function countView(photo) {
        const key = `${photo.id}/${photo.kind}`;
        if (viewed.has(key)) return;
        viewed.add(key);
        fetch(`${SITE}/api/view/${key}`, { mode: 'no-cors' }).catch(() => {});
    }

    const creditText = (photo) => `© ${photo.photographer || 'Unknown'}`;

    function showSmall(box, photos) {
        const image = picture(photos[0], 'thumbnail');
        image.addEventListener('error', () => box.remove());
        const credit = document.createElement('span');
        credit.className = 'photo-credit';
        credit.textContent = creditText(photos[0]);
        box.replaceChildren(image, credit);
    }

    function showGallery(box, photos) {
        const link = document.createElement('a');
        link.className = 'photo-main';
        link.target = '_blank';
        link.rel = 'noopener';
        const credit = document.createElement('p');
        const strip = document.createElement('div');
        strip.className = 'photo-strip';

        const show = (photo) => {
            const image = picture(photo, 'optimised');
            image.addEventListener('load', () => countView(photo));
            image.addEventListener('error', () => { image.hidden = true; });
            link.href = pageURL(photo);
            link.replaceChildren(image);
            credit.textContent = `${photo.carriage}, ${creditText(photo)}`;
            [...strip.children].forEach((button) => button.setAttribute('aria-pressed', button.dataset.id === String(photo.id)));
        };

        if (photos.length > 1) {
            photos.slice(0, MAX_PHOTOS).forEach((photo) => {
                const button = document.createElement('button');
                button.type = 'button';
                button.dataset.id = photo.id;
                button.title = `${photo.carriage}, ${creditText(photo)}`;
                const image = picture(photo, 'thumbnail');
                image.addEventListener('error', () => button.remove());
                button.append(image);
                button.addEventListener('click', () => show(photo));
                strip.append(button);
            });
        }

        const more = document.createElement('p');
        const site = document.createElement('a');
        site.href = SITE;
        site.target = '_blank';
        site.rel = 'noopener';
        site.textContent = 'Victorian Rail Photos';
        more.className = 'photo-source';
        more.append('Photos from ', site);

        show(photos[0]);
        box.replaceChildren(link, credit, strip, more);
    }

    async function fill(box) {
        const { mode, number, type } = box.dataset;
        const gallery = 'gallery' in box.dataset;
        try {
            const photos = await find(mode, 'live' in box.dataset ? liveNumber(number) : number, type);
            if (photos.length) (gallery ? showGallery : showSmall)(box, photos);
            else if (box.dataset.empty) box.textContent = box.dataset.empty;
            else box.remove();
        } catch (error) {
            if (box.dataset.empty) box.textContent = "Couldn't load photos";
            else box.remove();
        }
    }

    // photos load as you scroll to them
    const observer = 'IntersectionObserver' in window && new IntersectionObserver((entries) => {
        entries.filter((entry) => entry.isIntersecting).forEach((entry) => {
            observer.unobserve(entry.target);
            fill(entry.target);
        });
    }, { rootMargin: '300px' });

    const start = (root = document) => root.querySelectorAll('.vehicle-photo').forEach((box) => {
        if (observer) observer.observe(box);
        else fill(box);
    });

    document.addEventListener('DOMContentLoaded', () => start());
    return { fill, find };
})();
